import json, logging, re, subprocess, sys, uuid
from pathlib import Path
from django.conf import settings
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.http import Http404, FileResponse
from django.shortcuts import render, redirect
from django.urls import reverse
from django.utils.text import get_valid_filename
from django.views.decorators.http import require_GET, require_POST, require_http_methods

from .analysis_history import delete_history, history_page, save_history

log = logging.getLogger(__name__)
PROVIDERS = {'inox_sadla':'INOX - Sadla','inox_savarkundla':'INOX - Savarkundla/INOX - Bhendewadi','suzlon':'Suzlon','senvion':'Senvion'}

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
    return folder, {'run_id':run_id,'meta':meta,'dashboard':data,'physical':data['categories']['physical'],'non_physical':data['categories']['non_physical']}

@login_required
@require_http_methods(['GET','POST'])
def scada_data(request):
    provider=request.POST.get('provider','')
    context={'provider_options':PROVIDERS.items(),'selected_provider':provider,'history':history_page(request, 'scada')}
    if request.method=='GET': return render(request,'customer_dashboard/scada_data.html',context)
    upload=request.FILES.get('scada_file')
    if provider not in PROVIDERS or not upload or not upload.name.lower().endswith('.xlsx') or upload.size>100*1024*1024:
        messages.error(request,'Select a supported provider and an XLSX workbook up to 100 MB.')
        return render(request,'customer_dashboard/scada_data.html',context)
    run_id=uuid.uuid4().hex; folder=private_root()/run_id; out=folder/'results'
    try:
        out.mkdir(parents=True,exist_ok=False)
        src=folder/'uploaded_file.xlsx'
        with src.open('wb') as f:
            for chunk in upload.chunks(): f.write(chunk)
        tid=get_valid_filename(Path(upload.name).stem)[:100] or 'Turbine'
        scripts=Path(settings.BASE_DIR)/'customer_dashboard/services/scada'
        def run(script,*args):
            subprocess.run([sys.executable,str(scripts/script),*map(str,args)],cwd=str(settings.BASE_DIR),capture_output=True,text=True,check=True,timeout=900)
        run('multi_provider_scada.py',src,'--provider',provider,'--out',out,'--turbine-id',tid)
        csvs=list(out.glob('*_long_format.csv')); reports=list(out.glob('*_analysis.xlsx'))
        if len(csvs)!=1 or len(reports)!=1: raise RuntimeError('Expected one report and one CSV')
        run('intelligence.py',csvs[0],'--provider',provider,'--out',out/'intelligence.json')
        run('dashboard_engine.py',out/'intelligence.json','--out',out/'dashboard.json')
        run('kpi_engine.py',csvs[0],out/'dashboard.json')
        data=json.loads((out/'dashboard.json').read_text(encoding='utf-8'))
        if data['provider']!=provider: raise RuntimeError('Provider mismatch')
        meta={'owner':str(request.user.pk),'provider':PROVIDERS[provider],'turbine':tid,'report':reports[0].name,'csv':csvs[0].name}
        (folder/'metadata.json').write_text(json.dumps(meta),encoding='utf-8')
        history_meta=json.loads((out/'history_metadata.json').read_text(encoding='utf-8'))
        history_meta['provider']=PROVIDERS[provider]
        save_history(request, 'scada', run_id, history_meta)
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
    delete_history(request, 'scada', run_id, private_root())
    page = request.POST.get('page') or request.GET.get('page')
    url = reverse('scada_data')
    return redirect(f'{url}?page={page}' if page and page.isdigit() else url)
