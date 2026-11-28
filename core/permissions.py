"""
Role-based access helpers.

Roles are ranked:  viewer < editor < admin
  viewer  - read documents, read & write comments
  editor  - everything a viewer can do + create / edit documents, tag them
  admin   - everything + manage the workspace and its members
"""
from rest_framework.exceptions import PermissionDenied

ROLE_RANK = {"viewer": 1, "editor": 2, "admin": 3}


def get_role(user, workspace):
    from workspaces.models import WorkspaceMember

    return (
        WorkspaceMember.objects.filter(workspace=workspace, user=user)
        .values_list("role", flat=True)
        .first()
    )


def require_role(user, workspace, minimum):
    """Raise 403 unless `user` holds at least `minimum` role in `workspace`."""
    role = get_role(user, workspace)
    if role is None:
        raise PermissionDenied("You are not a member of this workspace.")
    if ROLE_RANK[role] < ROLE_RANK[minimum]:
        raise PermissionDenied(
            f"This action needs the '{minimum}' role; your role here is '{role}'."
        )
    return role


def member_workspace_ids(user):
    """IDs of every workspace the user belongs to (values_list: we only need IDs)."""
    from workspaces.models import WorkspaceMember

    return WorkspaceMember.objects.filter(user=user).values_list("workspace_id", flat=True)
