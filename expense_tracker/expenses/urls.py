from django.urls import path
from . import views

urlpatterns = [
    path('signup/', views.signup, name='signup'),
    path('', views.dashboard, name='dashboard'),
    path('add/', views.add_expense, name='add_expense'),
    path('edit/<int:expense_id>/', views.edit_expense, name='edit_expense'),
    path('delete/<int:expense_id>/', views.delete_expense, name='delete_expense'),
    path('export/csv/', views.export_expenses_csv, name='export_expenses_csv'),
    path('export/pdf/', views.export_expenses_pdf, name='export_expenses_pdf'),
]
