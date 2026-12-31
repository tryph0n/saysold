from django.contrib.auth.views import LogoutView
from django.urls import path

from . import views

urlpatterns = [
    path("", views.owed, name="owed"),
    path("sell/", views.write_first, {"kind": "sale"}, name="sell"),
    path("old/", views.write_first, {"kind": "old"}, name="old"),
    path("pay/", views.pay, name="pay"),
    path("customer/<uuid:pk>/", views.customer, name="customer"),
    path("customer/<uuid:pk>/edit/", views.edit, name="edit"),
    path("customer/<uuid:pk>/statement/", views.statement, name="statement"),
    path("customer/<uuid:pk>/<str:kind>/", views.write, name="write"),
    path("line/<uuid:last>/", views.correct, name="correct"),
    path("line/<uuid:last>/cancel/", views.cancel, name="cancel"),
    path("line/<uuid:last>/restore/", views.restore, name="restore"),
    path("saved/", views.in_phone, name="in_phone"),
    path("saved/<uuid:entry_id>/", views.saved, name="saved"),
    path("export/", views.export, name="export"),
    path("login/", views.SignIn.as_view(), name="login"),
    path("logout/", LogoutView.as_view(), name="logout"),
    path("health", views.health),
    path("offline/", views.offline, name="offline"),
    path("sw.js", views.service_worker),
    path("manifest.webmanifest", views.manifest, name="manifest"),
]
