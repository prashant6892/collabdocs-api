from django.contrib.auth import get_user_model
from django.db.models import Count, Q
from rest_framework import permissions, status, viewsets
from rest_framework.exceptions import PermissionDenied
from rest_framework.response import Response

from .serializers import UserRegisterSerializer, UserSerializer

User = get_user_model()


class UserViewSet(viewsets.ModelViewSet):
    """
    POST /api/users/        register (no auth needed)
    GET  /api/users/        list, filters: ?search=  ?joined_after=  ?joined_before=
    GET  /api/users/{id}/   retrieve
    PUT  /api/users/{id}/   update your own profile
    """

    http_method_names = ["get", "post", "put", "patch", "head", "options"]

    def get_permissions(self):
        if self.action == "create":
            return [permissions.AllowAny()]
        return [permissions.IsAuthenticated()]

    def get_serializer_class(self):
        return UserRegisterSerializer if self.action == "create" else UserSerializer

    def get_queryset(self):
        qs = User.objects.annotate(workspace_count=Count("memberships", distinct=True))
        params = self.request.query_params

        search = params.get("search")
        if search:
            qs = qs.filter(
                Q(username__icontains=search)
                | Q(email__icontains=search)
                | Q(first_name__icontains=search)
                | Q(last_name__icontains=search)
            )
        if params.get("joined_after"):
            qs = qs.filter(date_joined__date__gte=params["joined_after"])
        if params.get("joined_before"):
            qs = qs.filter(date_joined__date__lte=params["joined_before"])
        return qs.order_by("username")

    def create(self, request, *args, **kwargs):
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        user = serializer.save()
        user.workspace_count = 0  # brand-new user, no annotation available
        return Response(UserSerializer(user).data, status=status.HTTP_201_CREATED)

    def perform_update(self, serializer):
        if serializer.instance != self.request.user:
            raise PermissionDenied("You can only edit your own profile.")
        serializer.save()
