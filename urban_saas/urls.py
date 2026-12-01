from django.contrib import admin
from django.urls import path, include, re_path
from django.contrib.auth import views as auth_views
from django.conf import settings
from django.conf.urls.static import static

from logistics.views.auth import CustomLoginView, demo_quick_login_view
from urban_saas.views import custom_page_not_found_view, favicon_view

urlpatterns = [
    path('favicon.ico', favicon_view, name='favicon'),
    path('admin/', admin.site.urls),
    path('login/', CustomLoginView.as_view(), name='login'),
    path('login/demo/<str:role_key>/', demo_quick_login_view, name='demo_quick_login'),
    path('logout/', auth_views.LogoutView.as_view(), name='logout'),
    path('', include('logistics.urls')),
]

if settings.DEBUG:
    urlpatterns += static(settings.MEDIA_URL, document_root=settings.MEDIA_ROOT)

urlpatterns += [
    re_path(r'^.*$', custom_page_not_found_view, name='catch_all_not_found'),
]

handler404 = 'urban_saas.views.custom_page_not_found_view'
