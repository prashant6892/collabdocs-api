"""
Write paths for documents. Each function is one transaction.atomic() block:

    document row  +  DocumentVersion row  +  AuditLog row (via post_save signal)

Either all three are committed or none are.
"""
from django.db import transaction

from core.utils import maybe_simulate_failure

from .models import Document, DocumentVersion, Tag


def _snapshot_version(document, user):
    # Per-document numbering without a global counter. We hold a row lock on
    # the document (see update_document) so two concurrent saves cannot both
    # compute the same number; the UniqueConstraint is the final safety net.
    return DocumentVersion.objects.create(
        document=document,
        version_number=document.versions.count() + 1,
        title=document.title,
        content=document.content,
        status=document.status,
        edited_by=user,
    )


def _attach_tags(document, names, mode="add"):
    tags = [Tag.objects.get_or_create(name=n)[0] for n in names]
    if mode == "replace":
        document.tags.set(tags)
    elif mode == "remove":
        document.tags.remove(*tags)
    else:
        document.tags.add(*tags)


def create_document(*, user, validated_data, request=None):
    tag_names = validated_data.pop("tag_names", [])
    with transaction.atomic():
        document = Document(**validated_data, created_by=user, last_edited_by=user)
        document._actor = user
        document._audit_changes = {"title": document.title, "status": document.status}
        document.save()  # post_save signal writes the AuditLog row here
        _snapshot_version(document, user)
        if tag_names:
            _attach_tags(document, tag_names)
        if request is not None:
            maybe_simulate_failure(request)
    return document


def update_document(*, user, document_id, validated_data, request=None):
    validated_data.pop("tag_names", None)
    validated_data.pop("workspace", None)
    with transaction.atomic():
        # Lock the row for the rest of the transaction.
        document = Document.objects.select_for_update().get(pk=document_id)

        changes = {}
        for field, new in validated_data.items():
            old = getattr(document, field)
            if old != new:
                changes[field] = {"from": old if field != "content" else f"{len(old)} chars",
                                  "to": new if field != "content" else f"{len(new)} chars"}
                setattr(document, field, new)

        document.last_edited_by = user
        document._actor = user
        document._audit_changes = changes
        document.save()  # post_save signal writes the 'updated' AuditLog row
        version = _snapshot_version(document, user)
        if request is not None:
            maybe_simulate_failure(request)
    return document, version


def change_tags(*, document, names, mode):
    with transaction.atomic():
        _attach_tags(document, names, mode)
