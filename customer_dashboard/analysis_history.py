import re
import shutil
from datetime import date
from pathlib import Path
from django.contrib import messages
from django.core.paginator import Paginator
from django.http import Http404
from django.shortcuts import get_object_or_404
from .models import AnalysisHistory

def history_page(request, kind):
    raw_per_page = request.GET.get('per_page', '10')
    per_page = int(raw_per_page) if raw_per_page in {'5', '10', '25', '50'} else 10
    paginator = Paginator(AnalysisHistory.objects.filter(user=request.user, analysis_type=kind), per_page)
    page_obj = paginator.get_page(request.GET.get('page'))
    page_obj.per_page_value = per_page
    page_obj.page_range_elided = list(paginator.get_elided_page_range(page_obj.number, on_each_side=1, on_ends=1))
    return page_obj

def save_history(request, kind, run_id, metadata):
    def parse(value):
        return date.fromisoformat(value) if value else None
    AnalysisHistory.objects.create(user=request.user, analysis_type=kind, run_id=run_id,
        provider=metadata.get('provider') or 'Not specified',
        data_start=parse(metadata.get('data_start')), data_end=parse(metadata.get('data_end')))

def delete_history(request, kind, run_id, root):
    """Delete an owned AnalysisHistory record and its corresponding run folder."""
    if not re.fullmatch(r'[0-9a-f]{32}', run_id):
        raise Http404()
    item = get_object_or_404(AnalysisHistory, user=request.user, analysis_type=kind, run_id=run_id)
    item.delete()
    root_path = Path(root).resolve()
    folder = (root_path / run_id).resolve()
    if folder.parent == root_path and folder.exists():
        shutil.rmtree(folder, ignore_errors=True)
    messages.success(request, 'Analysis report deleted from history.')

