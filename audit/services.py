from .models import AuditLog


def log_action(*, actor, action, instance, workspace=None, changes=None):
    """
    Write an AuditLog row. Call this from INSIDE the transaction.atomic()
    block of the action being recorded, so that if the action rolls back
    the log entry rolls back with it.
    """
    return AuditLog.objects.create(
        actor=actor,
        action=action,
        model_name=instance.__class__.__name__,
        object_id=instance.pk,
        workspace=workspace,
        changes=changes or {},
    )
