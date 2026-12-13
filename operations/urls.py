from django.urls import path
from . import views
from .views import (AssignmentsView, CompanyProjectListView, ProjectDeleteView, ProjectDetailView, ProjectTimelineView,
                    ProjectUpdateView)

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
    path("project/<uuid:pk>/edit/", ProjectUpdateView.as_view(), name="project_edit"),
    path("project/<uuid:pk>/delete/", ProjectDeleteView.as_view(), name="project_delete"),
    path("assignments/", AssignmentsView.as_view(), name="project_assignments"),
    path('project/add/', views.ProjectCreateView.as_view(), name='project_add'),
]
