from django.db import models

 








from django.db import models

# Create your models here.

from django.db import models

class BreakdownReport(models.Model):
    gen_date = models.DateField()
    loc_no = models.CharField(max_length=50)
    breakdown_remarks = models.TextField()

    def __str__(self):
        return f"{self.loc_no} - {self.gen_date}"



from django.conf import settings

class AnalysisHistory(models.Model):
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    analysis_type = models.CharField(max_length=10, choices=[('pm','PM'),('scada','SCADA')])
    run_id = models.CharField(max_length=32)
    provider = models.TextField(blank=True)
    data_start = models.DateField(null=True, blank=True)
    data_end = models.DateField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-created_at', '-pk']
        constraints = [models.UniqueConstraint(fields=['analysis_type','run_id'], name='unique_analysis_history_run')]
        indexes = [models.Index(fields=['user','analysis_type','-created_at'], name='analysis_history_user_idx')]
