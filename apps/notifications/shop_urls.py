from django.urls import path

from . import views

app_name = "shop_notifications"

urlpatterns = [
    path("notifications/", views.CustomerNotificationsView.as_view(), name="notifications"),
    path("notifications/unread-count/", views.CustomerNotificationsUnreadView.as_view(),
         name="notifications-unread"),
    path("notifications/read-all/", views.CustomerNotificationsReadAllView.as_view(),
         name="notifications-read-all"),
    path("notifications/<uuid:item_id>/read/", views.CustomerFeedReadView.as_view(),
         name="notification-read"),
    path("me/notification-prefs/", views.NotificationPrefsView.as_view(),
         name="notification-prefs"),
]
