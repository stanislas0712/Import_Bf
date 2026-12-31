"""Espace entreprise : catégories de la boutique.

Droits : voir `catalog.view_category`, créer `catalog.add_category`, modifier
`catalog.change_category` (domaine « fiches »). Les taux propres à une catégorie (dédouanement,
marge) changent les prix de vente : ils restent dans l'administration. Une catégorie ne se
supprime pas, elle se désactive.
"""

from django import forms
from django.contrib import messages
from django.core.exceptions import PermissionDenied
from django.db.models import Count, Q
from django.forms.models import model_to_dict
from django.shortcuts import get_object_or_404, redirect, render
from django.utils.text import slugify

from apps.catalogue.models import Category
from apps.comptes.acces import company_required
from apps.comptes.forms import FieldClassMixin
from apps.journal import services as journal


def unique_slug(name: str) -> str:
    base = slugify(name)[:110] or "categorie"
    slug, n = base, 2
    while Category.objects.filter(slug=slug).exists():
        slug, n = f"{base}-{n}", n + 1
    return slug


class CategoryForm(FieldClassMixin, forms.ModelForm):
    class Meta:
        model = Category
        fields = ["name", "parent", "position", "is_active"]
        labels = {
            "name": "Nom",
            "parent": "Rangée dans",
            "position": "Ordre d'affichage",
            "is_active": "Visible sur le site",
        }
        help_texts = {
            "parent": "Laissez vide pour une catégorie principale du menu.",
            "position": "Le plus petit nombre s'affiche en premier.",
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["is_active"].widget.attrs.pop("class", None)
        # La boutique affiche deux niveaux : une catégorie principale et ses sous-catégories.
        parents = Q(parent__isnull=True)
        if self.instance.parent_id:
            parents |= Q(pk=self.instance.parent_id)
        self.fields["parent"].queryset = Category.objects.filter(parents).exclude(pk=self.instance.pk)
        self.fields["parent"].empty_label = "Catégorie principale"

    def clean(self):
        data = super().clean()
        parent, name = data.get("parent"), data.get("name")
        if parent and self.instance.pk and self.instance.children.exists():
            self.add_error("parent", "Cette catégorie a des sous-catégories : elle doit rester principale.")
        twins = Category.objects.filter(name__iexact=name or "", parent=parent).exclude(pk=self.instance.pk)
        if name and twins.exists():
            self.add_error("name", "Une catégorie porte déjà ce nom à cet endroit.")
        return data

    def save(self, commit=True):
        if not self.instance.pk:
            # L'adresse de la page ne change plus ensuite : les liens déjà partagés restent bons.
            self.instance.slug = unique_slug(self.cleaned_data["name"])
        return super().save(commit)


def _rows() -> list:
    """Catégories dans l'ordre du menu, chaque sous-catégorie sous sa parente."""
    children = {}
    for category in Category.objects.annotate(products_count=Count("products")).order_by("position", "name"):
        children.setdefault(category.parent_id, []).append(category)
    rows = []

    def walk(parent_id, depth):
        for category in children.get(parent_id, []):
            category.depth = depth
            rows.append(category)
            walk(category.pk, depth + 1)

    walk(None, 0)
    return rows


@company_required("catalog.view_category")
def categories(request):
    return render(request, "entreprise/categories.html", {"rows": _rows()})


@company_required("catalog.view_category")
def category_edit(request, pk=None):
    if not request.user.has_perm("catalog.change_category" if pk else "catalog.add_category"):
        raise PermissionDenied
    category = get_object_or_404(Category, pk=pk) if pk else None
    before = model_to_dict(category, fields=CategoryForm.Meta.fields) if category else {}
    form = CategoryForm(request.POST or None, instance=category)
    if request.method == "POST" and form.is_valid():
        saved = form.save()
        changes = journal.diff(before, model_to_dict(saved, fields=CategoryForm.Meta.fields))
        if changes:
            journal.record(
                journal.Action.PRODUCT_EDIT,
                actor=request.user,
                obj=saved,
                changes=changes,
                note="Catégorie modifiée" if pk else "Catégorie créée",
                request=request,
            )
        messages.success(request, f"Catégorie « {saved.name} » enregistrée.")
        return redirect("company:categories")
    return render(request, "entreprise/categorie.html", {"form": form, "category": category})
