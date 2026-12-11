import json, logging, re, subprocess, sys, uuid
from pathlib import Path
from django.conf import settings
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.db import DatabaseError
from django.http import Http404, FileResponse
from django.shortcuts import get_object_or_404, render, redirect
from django.urls import reverse
from django.utils.text import get_valid_filename
from django.views.decorators.http import require_GET, require_POST, require_http_methods

from core.energy_context import get_base_template, resolve_energy_context
from .analysis_history import delete_history, history_page, save_history
from .models import ScadaProvider

log = logging.getLogger(__name__)
BUILTIN_PROVIDERS = {
    'inox_sadla': {'label': 'INOX - Sadla', 'format': 'inox_wide', 'mapping': 'inox_sadla'},
    'inox_savarkundla': {'label': 'INOX - Savarkundla/INOX - Bhendewadi', 'format': 'inox_wide', 'mapping': 'inox_savarkundla'},
    'suzlon': {'label': 'Suzlon', 'format': 'suzlon_rows', 'mapping': 'suzlon'},
    'senvion': {'label': 'Senvion', 'format': 'senvion_rows', 'mapping': 'senvion'},
}
SOLAR_BUILTIN_PROVIDERS = {
    'solar_generic': {'label': 'Solar Plant SCADA (Auto-Detect)', 'format': 'auto', 'mapping': 'auto'},
}
PROVIDERS = {k: v['label'] for k, v in BUILTIN_PROVIDERS.items()}


def _history_kind(energy: str) -> str:
    return 's_scada' if energy == 'solar' else 'scada'


def _scada_redirect(energy: str, **params):
    url = reverse('scada_data')
    query = {'energy': energy, **{k: v for k, v in params.items() if v}}
    qs = '&'.join(f'{k}={v}' for k, v in query.items())
    return redirect(f'{url}?{qs}' if qs else url)


def get_provider_registry(energy: str = 'wind'):
    base = SOLAR_BUILTIN_PROVIDERS if energy == 'solar' else BUILTIN_PROVIDERS
    registry = {k: dict(v) for k, v in base.items()}
    custom = []
    try:
        for obj in ScadaProvider.objects.all():
            custom.append(obj)
            registry[obj.slug] = {
                'label': obj.name,
                'format': obj.workbook_format,
                'mapping': obj.mapping_profile,
            }
    except DatabaseError:
        pass
    return registry, custom

def private_root():
    return Path(getattr(settings, 'SCADA_PRIVATE_ROOT', Path(settings.BASE_DIR)/'private_scada_runs'))

def load_run(request, run_id):
    if not re.fullmatch(r'[0-9a-f]{32}',run_id): raise Http404
    folder=private_root()/run_id
    try:
        meta=json.loads((folder/'metadata.json').read_text(encoding='utf-8'))
        if meta['owner'] != str(request.user.pk): raise Http404
        data=json.loads((folder/'results/dashboard.json').read_text(encoding='utf-8'))
    except (OSError, ValueError, KeyError): raise Http404
    energy = meta.get('energy_type') or resolve_energy_context(request)
    return folder, {
        'run_id': run_id,
        'meta': meta,
        'dashboard': data,
        'physical': data['categories']['physical'],
        'non_physical': data['categories']['non_physical'],
        'energy_type': energy,
        'base_template': get_base_template(energy),
    }

@login_required
@require_http_methods(['GET','POST'])
def scada_data(request):
    energy = resolve_energy_context(request)
    registry, custom_providers = get_provider_registry(energy=energy)
    provider = request.POST.get('provider') or request.GET.get('provider', '')
    context = {
        'provider_options': [(slug, cfg['label']) for slug, cfg in registry.items()],
        'selected_provider': provider,
        'custom_providers': custom_providers,
        'provider_format_choices': ScadaProvider.FORMAT_CHOICES,
        'provider_mapping_choices': ScadaProvider.MAPPING_CHOICES,
        'history': history_page(request, _history_kind(energy)),
        'energy_type': energy,
        'base_template': get_base_template(energy),
    }
    if request.method=='GET': return render(request,'customer_dashboard/scada_data.html',context)
    upload=request.FILES.get('scada_file')
    if provider not in registry or not upload or not upload.name.lower().endswith('.xlsx') or upload.size>100*1024*1024:
        messages.error(request,'Select a supported provider and an XLSX workbook up to 100 MB.')
        return render(request,'customer_dashboard/scada_data.html',context)
    cfg = registry[provider]
    run_id=uuid.uuid4().hex; folder=private_root()/run_id; out=folder/'results'
    try:
        out.mkdir(parents=True,exist_ok=False)
        src=folder/'uploaded_file.xlsx'
        with src.open('wb') as f:
            for chunk in upload.chunks(): f.write(chunk)
        tid=get_valid_filename(Path(upload.name).stem)[:100] or ('Solar Plant' if energy == 'solar' else 'Turbine')
        scripts=Path(settings.BASE_DIR)/'customer_dashboard/services/scada'
        def run(script,*args):
            subprocess.run([sys.executable,str(scripts/script),*map(str,args)],cwd=str(settings.BASE_DIR),capture_output=True,text=True,check=True,timeout=900)
        run('multi_provider_scada.py',src,'--provider',provider,'--format',cfg['format'],'--out',out,'--turbine-id',tid)
        csvs=list(out.glob('*_long_format.csv')); reports=list(out.glob('*_analysis.xlsx'))
        if len(csvs)!=1 or len(reports)!=1: raise RuntimeError('Expected one report and one CSV')
        run('intelligence.py',csvs[0],'--provider',provider,'--mapping-profile',cfg['mapping'],'--out',out/'intelligence.json')
        run('dashboard_engine.py',out/'intelligence.json','--out',out/'dashboard.json')
        run('kpi_engine.py',csvs[0],out/'dashboard.json')
        data=json.loads((out/'dashboard.json').read_text(encoding='utf-8'))
        if data['provider']!=provider: raise RuntimeError('Provider mismatch')
        meta={'owner':str(request.user.pk),'provider':cfg['label'],'turbine':tid,'report':reports[0].name,'csv':csvs[0].name,'energy_type':energy}
        (folder/'metadata.json').write_text(json.dumps(meta),encoding='utf-8')
        history_meta=json.loads((out/'history_metadata.json').read_text(encoding='utf-8'))
        history_meta['provider']=cfg['label']
        save_history(request, _history_kind(energy), run_id, history_meta)
        return redirect('scada_completed',run_id=run_id)
    except Exception as exc:
        log.exception('SCADA run %s failed',run_id)
        if isinstance(exc,subprocess.CalledProcessError): log.error('SCADA subprocess: %s',exc.stderr[-4000:] if exc.stderr else exc.stdout)
        messages.error(request,'SCADA processing failed. Check the Django terminal for details. Confirm the provider and workbook format.')
        return render(request,'customer_dashboard/scada_data.html',context)

@login_required
@require_GET
def scada_completed(request,run_id):
    _,ctx=load_run(request,run_id); return render(request,'customer_dashboard/scada_completed.html',ctx)

@login_required
@require_GET
def scada_overview(request,run_id):
    _,ctx=load_run(request,run_id); return render(request,'customer_dashboard/scada_overview.html',ctx)

@login_required
@require_GET
def scada_category(request,run_id,category):
    if category not in ('physical','non_physical'): raise Http404
    _,ctx=load_run(request,run_id); data=ctx['dashboard']['categories'][category]
    ctx.update(category=category,section=data,heading='Physical parameters' if category=='physical' else 'Non-physical parameters')
    ctx['forecast_options']=sorted(data['forecasts'],key=lambda f:(not f['beats_persistence'],f['parameter']))
    ctx['chart_data']={'trends':data.get('trends',{}),'components':data['components'],'forecasts':ctx['forecast_options'],'power':ctx['dashboard']['power_baselines'] if category=='non_physical' else []}
    return render(request,'customer_dashboard/scada_category.html',ctx)

@login_required
@require_GET
def scada_download(request,run_id,kind):
    folder,ctx=load_run(request,run_id)
    names={'report':ctx['meta']['report'],'csv':ctx['meta']['csv'],'dashboard':'dashboard.json','intelligence':'intelligence.json'}
    if kind not in names: raise Http404
    path=folder/'results'/Path(names[kind]).name
    if not path.is_file(): raise Http404
    return FileResponse(path.open('rb'),as_attachment=True,filename=path.name)

@login_required
@require_POST
def scada_delete(request, run_id):
    energy = resolve_energy_context(request)
    delete_history(request, _history_kind(energy), run_id, private_root())
    page = request.POST.get('page') or request.GET.get('page')
    return _scada_redirect(energy, page=page if (page and page.isdigit()) else None)

@login_required
@require_POST
def scada_add_provider(request):
    energy = resolve_energy_context(request)
    name = (request.POST.get('provider_name') or '').strip()
    workbook_format = request.POST.get('workbook_format') or 'auto'
    mapping_profile = request.POST.get('mapping_profile') or 'auto'
    valid_formats = {k for k, _ in ScadaProvider.FORMAT_CHOICES}
    valid_mappings = {k for k, _ in ScadaProvider.MAPPING_CHOICES}
    if not name or len(name) > 120 or workbook_format not in valid_formats or mapping_profile not in valid_mappings:
        messages.error(request, 'Enter a valid provider name, workbook format, and mapping profile.')
        return _scada_redirect(energy)

    existing = ScadaProvider.objects.filter(name__iexact=name).first()
    if existing:
        messages.info(request, f'Provider "{existing.name}" already exists and has been selected.')
        return _scada_redirect(energy, provider=existing.slug)

    base_slug = re.sub(r'[^a-z0-9]+', '_', name.lower()).strip('_') or 'custom_provider'
    base_slug = base_slug[:55]
    slug = base_slug
    idx = 2
    used = set(BUILTIN_PROVIDERS) | set(SOLAR_BUILTIN_PROVIDERS) | set(ScadaProvider.objects.values_list('slug', flat=True))
    while slug in used:
        slug = f'{base_slug[:50]}_{idx}'
        idx += 1

    obj = ScadaProvider.objects.create(
        slug=slug,
        name=name,
        workbook_format=workbook_format,
        mapping_profile=mapping_profile,
        created_by=request.user,
    )
    messages.success(request, f'Provider "{obj.name}" added and ready to use.')
    return _scada_redirect(energy, provider=obj.slug)

@login_required
@require_POST
def scada_delete_provider(request, slug):
    energy = resolve_energy_context(request)
    obj = get_object_or_404(ScadaProvider, slug=slug)
    label = obj.name
    obj.delete()
    messages.success(request, f'Custom provider "{label}" removed.')
    return _scada_redirect(energy)
