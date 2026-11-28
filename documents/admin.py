from django.contrib import admin

from .models import Comment, Document, DocumentVersion, Tag


@admin.register(Document)
class DocumentAdmin(admin.ModelAdmin):
    list_display = ("title", "workspace", "status", "created_by", "updated_at")
    list_filter = ("status",)
    search_fields = ("title", "content")


admin.site.register(DocumentVersion)
admin.site.register(Comment)
admin.site.register(Tag)
