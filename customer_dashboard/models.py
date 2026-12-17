from django.conf import settings
from django.db import models

class BreakdownReport(models.Model):
    gen_date = models.DateField()
    loc_no = models.CharField(max_length=50)
    breakdown_remarks = models.TextField()

    def __str__(self):
        return f"{self.loc_no} - {self.gen_date}"


class AnalysisHistory(models.Model):
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    analysis_type = models.CharField(max_length=10, choices=[('pm','PM'),('scada','SCADA'),('s_pm','Solar PM'),('s_scada','Solar SCADA')])
    run_id = models.CharField(max_length=32)
    provider = models.TextField(blank=True)
    data_start = models.DateField(null=True, blank=True)
    data_end = models.DateField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-created_at', '-pk']
        constraints = [models.UniqueConstraint(fields=['analysis_type','run_id'], name='unique_analysis_history_run')]
        indexes = [models.Index(fields=['user','analysis_type','-created_at'], name='analysis_history_user_idx')]


class ScadaProvider(models.Model):
    FORMAT_CHOICES = [
        ('auto', 'Auto-detect (.xlsx)'),
        ('inox_wide', 'INOX Wide Interval Format'),
        ('suzlon_rows', 'Suzlon Row Format (Local Time)'),
        ('senvion_rows', 'Senvion Row Format (timestampvalue)'),
        ('generic_rows', 'Generic Row-wise SCADA (.xlsx)'),
    ]
    MAPPING_CHOICES = [
        ('auto', 'Smart Auto-Mapping'),
        ('inox_sadla', 'INOX Sadla Mapping'),
        ('inox_savarkundla', 'INOX Savarkundla / Bhendewadi Mapping'),
        ('inox_vaspeth', 'INOX Vaspeth Mapping'),
        ('suzlon', 'Suzlon Mapping'),
        ('senvion', 'Senvion Mapping'),
    ]

    slug = models.SlugField(max_length=64, unique=True)
    name = models.CharField(max_length=120)
    workbook_format = models.CharField(max_length=24, choices=FORMAT_CHOICES, default='auto')
    mapping_profile = models.CharField(max_length=32, choices=MAPPING_CHOICES, default='auto')
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['name']

    def __str__(self):
        return self.name


class PrescriptiveWorkOrder(models.Model):
    user = models.ForeignKey(
        "auth.User",
        on_delete=models.CASCADE,
        related_name="prescriptive_work_orders",
    )
    energy_type = models.CharField(max_length=16, default="solar")
    provider = models.CharField(max_length=150, blank=True, default="")
    asset_id = models.CharField(max_length=150)
    rds_code = models.CharField(max_length=50)
    component = models.CharField(max_length=150, blank=True, default="")
    risk_index = models.PositiveSmallIntegerField()
    failure_prob_30d = models.FloatField(null=True, blank=True)
    recommendation = models.TextField()
    last_event_date = models.DateField(null=True, blank=True)
    status = models.CharField(max_length=16, default="OPEN")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "prescriptive_workorder"
        constraints = [
            models.UniqueConstraint(
                fields=("user", "energy_type", "provider", "asset_id", "rds_code"),
                name="uniq_prescriptive_workorder_component",
            ),
        ]
        ordering = ["-risk_index", "asset_id", "rds_code"]

    def __str__(self):
        return f"{self.asset_id} - {self.rds_code} ({self.risk_index})"
