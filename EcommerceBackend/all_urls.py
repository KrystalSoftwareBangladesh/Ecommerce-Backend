# EcommerceBackend/all_urls.py
from user_api import urls as user_urls
from customer_api import urls as customer_urls
from account_api import urls as account_urls
from transaction_api import urls as transaction_urls
from category_api import urls as category_urls
from supplier_api import urls as supplier_urls
from product_api import urls as product_urls
from inventory_api import urls as inventory_urls
from purchase_api import urls as purchase_urls
from sale_api import urls as sale_urls
from origin_api import urls as origin_urls
from review_api import urls as review_urls
from meta_api import urls as meta_urls
from wishlist_api import urls as wishlist_urls
from cart_api import urls as cart_urls
from content_security_api import urls as content_security_urls
from request_log_api import urls as request_log_urls
from blog_api import urls as blog_urls
from banner_api import urls as banner_ulrs
from shipping_api import urls as shipping_urls
from checkout_api import urls as checkout_urls
from email_api import urls as email_urls
from cms_api import urls as cms_urls
from system_builder_api import urls as system_builder_urls
from product_question_api import urls as product_question_urls
from sms_api import urls as sms_urls
from price_watch_api import urls as price_watch_urls
from campaign_api import urls as campaign_urls
from analytics_api import urls as analytics_urls


urlpatterns = []

urlpatterns += user_urls.urlpatterns
urlpatterns += customer_urls.urlpatterns
urlpatterns += account_urls.urlpatterns
urlpatterns += transaction_urls.urlpatterns
urlpatterns += category_urls.urlpatterns
urlpatterns += supplier_urls.urlpatterns
urlpatterns += product_urls.urlpatterns
urlpatterns += inventory_urls.urlpatterns
urlpatterns += purchase_urls.urlpatterns
urlpatterns += sale_urls.urlpatterns
urlpatterns += origin_urls.urlpatterns
urlpatterns += review_urls.urlpatterns
urlpatterns += meta_urls.urlpatterns
urlpatterns += wishlist_urls.urlpatterns
urlpatterns += cart_urls.urlpatterns
urlpatterns += content_security_urls.urlpatterns
urlpatterns += request_log_urls.urlpatterns
urlpatterns += blog_urls.urlpatterns
urlpatterns += banner_ulrs.urlpatterns
urlpatterns += shipping_urls.urlpatterns
urlpatterns += checkout_urls.urlpatterns
urlpatterns += email_urls.urlpatterns
urlpatterns += cms_urls.urlpatterns
urlpatterns += system_builder_urls.urlpatterns
urlpatterns += product_question_urls.urlpatterns
urlpatterns += sms_urls.urlpatterns
urlpatterns += price_watch_urls.urlpatterns
urlpatterns += campaign_urls.urlpatterns
urlpatterns += analytics_urls.urlpatterns
