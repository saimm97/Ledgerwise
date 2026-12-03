from django.urls import path
from . import views
from .views import AssignmentsView, CompanyProjectListView, ProjectDetailView, ProjectTimelineView

urlpatterns = [
    path(
        "company/<uuid:pk>/projects/",
        CompanyProjectListView.as_view(),
        name="company_projects",
    ),
    path(
        "project/<uuid:pk>/",
        ProjectDetailView.as_view(),
        name="project_detail",
    ),
    path(
        "project/<uuid:pk>/timeline/",
        ProjectTimelineView.as_view(),
        name="project_timeline",
    ),
    path("assignments/", AssignmentsView.as_view(), name="project_assignments"),
    path('project/add/', views.ProjectCreateView.as_view(), name='project_add'),
]
