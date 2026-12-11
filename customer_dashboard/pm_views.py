import json
import logging
import re
import subprocess
import sys
from pathlib import Path
from uuid import uuid4
from django.conf import settings
from django.contrib.auth.decorators import login_required
from django.http import Http404, FileResponse
from django.shortcuts import render, redirect
from django.urls import reverse
from django.views.decorators.http import require_http_methods, require_GET, require_POST

from core.energy_context import get_base_template, resolve_energy_context
from .analysis_history import delete_history, history_page, save_history

logger = logging.getLogger(__name__)
ROOT = Path(settings.BASE_DIR) / 'private_pm_runs'
REPORT = 'results/dashboard.json'


def _pm_history_kind(energy: str) -> str:
    return 's_pm' if energy == 'solar' else 'pm'


def owned_run(request, run_id):
    if not re.fullmatch(r'[0-9a-f]{32}', run_id):
        raise Http404()
    folder = ROOT / run_id
    try:
        owner_meta = json.loads((folder / 'owner.json').read_text())
        owner = owner_meta['owner']
    except (OSError, ValueError, KeyError):
        raise Http404()
    if owner != str(request.user.pk) or not (folder / REPORT).is_file():
        raise Http404()
    energy = owner_meta.get('energy_type') or resolve_energy_context(request)
    return folder, energy


@login_required
@require_http_methods(['GET', 'POST'])
def pm_data(request):
    energy = resolve_energy_context(request)
    kind = _pm_history_kind(energy)
    context = {
        'history': history_page(request, kind),
        'energy_type': energy,
        'base_template': get_base_template(energy),
    }
    if request.method == 'GET':
        return render(request, 'customer_dashboard/pm_data.html', context)
    operations = request.FILES.get('operations_file')
    pm = request.FILES.get('pm_file')
    if any(not f or not f.name.lower().endswith('.xlsx') or f.size > 100*1024*1024 for f in (operations, pm)):
        return render(request, 'customer_dashboard/pm_data.html', {**context, 'error': 'Upload both .xlsx workbooks (maximum 100 MB each).'}, status=400)
    run_id = uuid4().hex
    folder = ROOT / run_id
    try:
        folder.mkdir(parents=True)
        for upload, name in [(operations, 'operations.xlsx'), (pm, 'pm.xlsx')]:
            with (folder / name).open('wb') as dest:
                for chunk in upload.chunks():
                    dest.write(chunk)
        script = Path(__file__).parent / 'services/pm/pm_intelligence.py'
        with (folder / 'analysis.log').open('w', encoding='utf-8') as log:
            subprocess.run([sys.executable, str(script), '--pm', str(folder/'pm.xlsx'), '--operations', str(folder/'operations.xlsx'), '--out', str(folder/'results')], cwd=folder, stdout=log, stderr=subprocess.STDOUT, check=True, timeout=900)
        if not (folder / REPORT).is_file():
            raise RuntimeError('Dashboard not generated')
        (folder / 'owner.json').write_text(json.dumps({'owner': str(request.user.pk), 'energy_type': energy}))
        metadata = json.loads((folder / REPORT).read_text(encoding='utf-8'))['history_metadata']
        save_history(request, kind, run_id, metadata)
    except Exception:
        logger.exception('PM analysis failed: %s', run_id)
        return render(request, 'customer_dashboard/pm_data.html', {**context, 'error': 'Analysis failed. Check workbook formats or contact the administrator.'}, status=400)
    return redirect('pm_completed', run_id=run_id)


@login_required
@require_GET
def pm_completed(request, run_id):
    _, energy = owned_run(request, run_id)
    return render(request, 'customer_dashboard/pm_completed.html', {
        'run_id': run_id,
        'energy_type': energy,
        'base_template': get_base_template(energy),
    })


@login_required
@require_GET
def pm_results(request, run_id):
    folder, energy = owned_run(request, run_id)
    data = json.loads((folder / REPORT).read_text(encoding='utf-8'))
    return render(request, 'customer_dashboard/pm_results.html', {
        'run_id': run_id,
        'dashboard': data,
        'energy_type': energy,
        'base_template': get_base_template(energy),
    })


@login_required
@require_GET
def pm_report(request, run_id):
    # Retain URL compatibility; native dashboard no longer uses an iframe.
    owned_run(request, run_id)
    return redirect('pm_results', run_id=run_id)


@login_required
@require_GET
def pm_download(request, run_id):
    folder, _ = owned_run(request, run_id)
    return FileResponse((folder/'results/PM_Intelligence_11_Deliverables.xlsx').open('rb'), as_attachment=True, filename='PM_Intelligence_11_Deliverables.xlsx')


@login_required
@require_POST
def pm_delete(request, run_id):
    energy = resolve_energy_context(request)
    delete_history(request, _pm_history_kind(energy), run_id, ROOT)
    page = request.POST.get('page') or request.GET.get('page')
    url = reverse('pm_data')
    params = [f'energy={energy}']
    if page and page.isdigit():
        params.append(f'page={page}')
    return redirect(f'{url}?{"&".join(params)}')
