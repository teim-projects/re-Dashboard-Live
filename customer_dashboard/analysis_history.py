from datetime import date
from django.core.paginator import Paginator
from .models import AnalysisHistory

def history_page(request, kind):
    return Paginator(AnalysisHistory.objects.filter(user=request.user, analysis_type=kind), 10).get_page(request.GET.get('page'))

def save_history(request, kind, run_id, metadata):
    def parse(value):
        return date.fromisoformat(value) if value else None
    AnalysisHistory.objects.create(user=request.user, analysis_type=kind, run_id=run_id,
        provider=metadata.get('provider') or 'Not specified',
        data_start=parse(metadata.get('data_start')), data_end=parse(metadata.get('data_end')))
