from django.urls import path

from . import espace

app_name = "company"

urlpatterns = [
    path("", espace.dashboard, name="dashboard"),
    path("utilisateurs/", espace.users, name="users"),
    path("utilisateurs/nouveau/", espace.user_create, name="user_create"),
    path("utilisateurs/<int:pk>/", espace.user_detail, name="user"),
    path("journal/", espace.audit_log, name="audit"),
]
