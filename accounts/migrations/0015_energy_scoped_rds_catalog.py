from django.db import migrations, models


SOLAR_CATALOG = [
    {
        "rds_code": "MSA10",
        "system_code": "MSA",
        "system_name": "Inverter System (MSA)",
        "subsystem_name": "Inverter System",
        "standard_component": "Central Inverter Unit",
        "keywords": "ac over current, power swing, inverter tripped, central inverter",
    },
    {
        "rds_code": "MSA11",
        "system_code": "MSA",
        "system_name": "Inverter System (MSA)",
        "subsystem_name": "Inverter System",
        "standard_component": "IGBT Stack & Gate Driver Board",
        "keywords": "igbt, gate drive, driver board, smps card",
    },
    {
        "rds_code": "MSA12",
        "system_code": "MSA",
        "system_name": "Inverter System (MSA)",
        "subsystem_name": "Inverter System",
        "standard_component": "DC Input / String Protection",
        "keywords": "dc under voltage, dc over current, dc unbalance, dc output",
    },
    {
        "rds_code": "MSA13",
        "system_code": "MSA",
        "system_name": "Inverter System (MSA)",
        "subsystem_name": "Inverter System",
        "standard_component": "AC/DC Current Sensor (CT)",
        "keywords": "ac ct, dc ct, current transformer",
    },
    {
        "rds_code": "MSB10",
        "system_code": "MSB",
        "system_name": "Substation & Transformer (MSB)",
        "subsystem_name": "Substation & Transformer",
        "standard_component": "Power Transformer & HV Isolator",
        "keywords": "ptr, transformer, pad clamp, isolator",
    },
    {
        "rds_code": "MSB20",
        "system_code": "MSB",
        "system_name": "Substation & Transformer (MSB)",
        "subsystem_name": "Substation & Transformer",
        "standard_component": "Vacuum Circuit Breaker (VCB)",
        "keywords": "vcb, interrupter, breaker",
    },
    {
        "rds_code": "MXA10",
        "system_code": "MXA",
        "system_name": "Grid & Evacuation (MXA)",
        "subsystem_name": "Grid & Evacuation",
        "standard_component": "33kV/132kV Feeder & Grid Line",
        "keywords": "feeder, 132 kv, earth fault, e/f, o/c, over current, grid fluctuation, grid flactuation, bird hit, monkey",
    },
    {
        "rds_code": "MXA20",
        "system_code": "MXA",
        "system_name": "Grid & Environmental (MXA)",
        "subsystem_name": "Grid & Environmental",
        "standard_component": "Weather Precautionary Shutdown",
        "keywords": "heavy winds, thunder, rain, safety precaution",
    },
]


def seed_solar_catalog(apps, schema_editor):
    catalog = apps.get_model("accounts", "RDSCatalog")
    for entry in SOLAR_CATALOG:
        catalog.objects.update_or_create(
            energy_type="solar",
            rds_code=entry["rds_code"],
            defaults={
                "system_code": entry["system_code"],
                "system_name": entry["system_name"],
                "subsystem_name": entry["subsystem_name"],
                "standard_component": entry["standard_component"],
                "canonical_keywords": entry["keywords"],
                "description": entry["keywords"],
                "is_active": True,
            },
        )


def remove_solar_catalog(apps, schema_editor):
    catalog = apps.get_model("accounts", "RDSCatalog")
    catalog.objects.filter(energy_type="solar").delete()


class Migration(migrations.Migration):

    dependencies = [
        ("accounts", "0014_enrich_rds_catalog_taxonomy"),
    ]

    operations = [
        migrations.AlterField(
            model_name="rdscatalog",
            name="rds_code",
            field=models.CharField(db_index=True, max_length=50),
        ),
        migrations.AddField(
            model_name="rdscatalog",
            name="id",
            field=models.BigAutoField(
                auto_created=True,
                primary_key=True,
                serialize=False,
                verbose_name="ID",
            ),
        ),
        migrations.AddField(
            model_name="rdscatalog",
            name="energy_type",
            field=models.CharField(db_index=True, default="wind", max_length=16),
        ),
        migrations.AddConstraint(
            model_name="rdscatalog",
            constraint=models.UniqueConstraint(
                fields=("energy_type", "rds_code"),
                name="uniq_rds_energy_code",
            ),
        ),
        migrations.RunPython(seed_solar_catalog, remove_solar_catalog),
    ]
