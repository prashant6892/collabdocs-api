"""
Audit trail for Document saves.

Why there is a pre_save receiver as well as post_save
----------------------------------------------------
The brief asks us to use `instance._state.adding` to tell a create from an
update. Django flips `_state.adding` to False *before* it sends post_save
(see Model.save_base), so reading it inside post_save would always say
"update". We therefore capture it in pre_save, while it is still accurate,
and read the captured value in post_save.

Because the view saves the document inside transaction.atomic(), and signals
run synchronously in the same thread and DB connection, the AuditLog row
below is part of the same transaction: if anything later in the block fails,
the log entry is rolled back together with the document and its version.
"""
from django.db.models.signals import post_save, pre_save
from django.dispatch import receiver

from audit.models import AuditLog
from audit.services import log_action

from .models import Document


@receiver(pre_save, sender=Document, dispatch_uid="document_capture_adding")
def capture_adding_state(sender, instance, **kwargs):
    instance._audit_is_new = instance._state.adding


@receiver(post_save, sender=Document, dispatch_uid="document_audit_log")
def write_document_audit_log(sender, instance, created, **kwargs):
    if kwargs.get("raw"):  # skip fixture loading
        return

    is_new = getattr(instance, "_audit_is_new", created)
    action = AuditLog.Action.CREATED if is_new else AuditLog.Action.UPDATED

    # The brief specifies created_by as the actor. On updates the view also
    # attaches the editing user as _actor, which is more accurate if present.
    actor = getattr(instance, "_actor", None) or instance.created_by

    log_action(
        actor=actor,
        action=action,
        instance=instance,
        workspace=instance.workspace,
        changes=getattr(instance, "_audit_changes", {}),
    )
