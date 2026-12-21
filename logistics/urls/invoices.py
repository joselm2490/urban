from django.urls import path
from logistics import views

urlpatterns = [
    path('invoices/', views.invoice_list_view, name='invoice_list'),
    path('invoices/export/csv/', views.invoice_export_csv_view, name='invoice_export_csv'),
    path('invoices/<int:pk>/', views.invoice_detail_view, name='invoice_detail'),
    path('invoices/<int:pk>/edit/', views.invoice_edit_view, name='invoice_edit'),
    path('invoices/<int:pk>/pdf/', views.invoice_pdf_view, name='invoice_pdf'),
    path('invoices/<int:pk>/cancel/', views.invoice_cancel_view, name='invoice_cancel'),
    path('invoices/<int:pk>/pay/', views.invoice_pay_view, name='invoice_pay'),
    path('invoices/<int:pk>/reissue/', views.invoice_reissue_view, name='invoice_reissue'),
    path('invoices/<int:pk>/payment-info/', views.api_invoice_payment_info_view, name='api_invoice_payment_info'),
    path('invoices/<int:pk>/process-payment/', views.api_process_invoice_payment_view, name='api_process_invoice_payment'),
    path('invoices/payments/check-reference/', views.api_check_payment_reference_view, name='api_check_payment_reference'),
    path('api/invoices/<int:pk>/detail/', views.api_invoice_detail_json, name='api_invoice_detail_json'),

    path('payments/', views.payment_list_view, name='payment_list'),
    path('payments/export/csv/', views.payment_export_csv_view, name='payment_export_csv'),
    path('api/payments/<int:pk>/detail/', views.api_payment_detail_json, name='api_payment_detail_json'),
]
