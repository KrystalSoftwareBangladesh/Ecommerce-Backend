from django.contrib.auth.backends import ModelBackend
from django.contrib.auth import get_user_model

from user_api.credentials import find_user_by_credential

UserModel = get_user_model()


class EmailOrUsernameBackend(ModelBackend):
    """Email, username or phone number, as the login endpoint does."""

    def authenticate(self, request, username=None, password=None, **kwargs):
        if username is None:
            username = kwargs.get(UserModel.USERNAME_FIELD)

        user = find_user_by_credential(username)
        if user is None:
            # Spend the same time as a real check (as Django does).
            UserModel().set_password(password)
            return None

        if user.check_password(password) and self.user_can_authenticate(user):
            return user
        return None
