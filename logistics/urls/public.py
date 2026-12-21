from django.urls import path
from logistics import views

urlpatterns = [
    path('', views.public_home_view, name='public_home'),
    path('track/', views.public_tracking_search_view, name='public_tracking_search'),
    path('track/<str:tracking_code>/', views.public_tracking_detail_view, name='public_tracking_detail'),
    path('api/track/<str:tracking_code>/', views.api_tracking_snapshot, name='api_tracking_snapshot'),
    path('api/track/<str:tracking_code>/stream/', views.api_tracking_sse, name='api_tracking_sse'),
    path('api/track/<str:tracking_code>/simulate-step/', views.api_tracking_simulate_step, name='api_tracking_simulate_step'),

    path('cotizador/', views.public_price_calculator_view, name='public_price_calculator'),
    path('api/public/quote/', views.api_public_quote, name='api_public_quote'),
    path('oficinas/', views.public_office_locator_view, name='public_office_locator'),
    path('api/public/offices/', views.api_public_offices, name='api_public_offices'),
    path('api/exchange-rate/sync/', views.api_sync_exchange_rate, name='api_sync_exchange_rate'),
]
