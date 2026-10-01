"""
Category pages (/categories/<slug>): a permanent readable slug and an optional
intro. Existing categories get slugs from their names - roots first, so they
keep the plain name; a clashing subcategory becomes "<parent>-<name>", then a
number is added.
"""
from django.db import migrations, models
from django.utils.text import slugify


def backfill_slugs(apps, schema_editor):
    Category = apps.get_model("catalog", "Category")
    names = dict(Category.objects.values_list("id", "name"))
    taken = set()
    for c in Category.objects.order_by(models.F("parent").asc(nulls_first=True), "sort_order", "name"):
        base = (slugify(c.name) or "category")[:80]
        slug = base
        if slug in taken and c.parent_id:
            combined = f"{slugify(names.get(c.parent_id, ''))}-{base}"[:80].strip("-")
            if combined and combined not in taken:
                slug = combined
        n = 2
        while slug in taken:
            slug = f"{base}-{n}"
            n += 1
        taken.add(slug)
        c.slug = slug
        c.save(update_fields=["slug"])


class Migration(migrations.Migration):

    dependencies = [
        ("catalog", "0005_dutyclass_hs_codes"),
    ]

    operations = [
        # Added without an index: the unique step below creates both PostgreSQL
        # indexes (the plain one and the "_like" one) itself. Indexing here too
        # makes that step fail with "relation ..._like already exists".
        migrations.AddField(
            model_name="category",
            name="slug",
            field=models.SlugField(max_length=90, null=True, blank=True, db_index=False),
        ),
        migrations.AddField(
            model_name="category",
            name="description",
            field=models.TextField(
                blank=True, default="", max_length=600,
                help_text="Intro shown at the top of the category page; also its search-result description."),
            preserve_default=False,
        ),
        migrations.RunPython(backfill_slugs, migrations.RunPython.noop),
        migrations.AlterField(
            model_name="category",
            name="slug",
            field=models.SlugField(
                max_length=90, unique=True,
                help_text="The category page's web address (/categories/<slug>). Set once from the name and "
                          "kept on rename - changing it breaks links and search rankings."),
        ),
    ]
