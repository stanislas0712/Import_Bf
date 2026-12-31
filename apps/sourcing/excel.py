"""Import Excel des propositions (cahier v2, § 4) : même fichier modèle que l'espace gestionnaire.

Chaque ligne est validée avec le formulaire de saisie à l'écran ; si une seule ligne est
invalide, rien n'est importé. Les photos s'ajoutent ensuite proposition par proposition.
"""

from django.db import transaction
from django.utils.translation import gettext as _

from apps.gestionnaire.excel import ImportError_, parse_rows, template_workbook  # noqa: F401

from .forms import ProposalForm
from .models import ProposalVariant

# Colonnes du modèle (gestionnaire.excel) → champs de la proposition.
FIELDS = {"name_original": "name", "description_original": "description"}


@transaction.atomic
def import_proposals(uploaded, supplier):
    """Crée les propositions et renvoie leur liste, ou lève ImportError_."""
    from . import services

    rows = parse_rows(uploaded)
    valid, errors = [], []
    for index, data in rows:
        form = ProposalForm(data={FIELDS.get(k, k): v for k, v in data.items()})
        if form.is_valid():
            valid.append((form, data["variants"]))
        else:
            for field, messages in form.errors.items():
                label = form.fields[field].label if field in form.fields else field
                errors.append(
                    _("Ligne %(row)s — %(field)s : %(errors)s")
                    % {"row": index, "field": label, "errors": " ".join(messages)}
                )
    if errors:
        raise ImportError_(errors)
    created = []
    for form, variants in valid:
        proposal = form.save(commit=False)
        proposal.supplier = supplier
        proposal.save()
        labels = [v.strip() for v in (variants or "").replace("；", ";").split(";") if v.strip()][:30]
        for label in labels:
            ProposalVariant.objects.create(proposal=proposal, label=label[:120], stock=proposal.stock)
        services.proposal_saved(proposal, supplier, created=True)
        created.append(proposal)
    return created
