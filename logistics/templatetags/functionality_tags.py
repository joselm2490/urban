from django import template
from logistics.services.permissions import user_has_functionality

register = template.Library()


@register.filter(name='has_functionality')
def has_functionality(user, codename):
    """
    Check if a user has the given functionality permission (or any of a comma-separated list).
    Super Admin bypasses; regular users are checked strictly against user.functionalities.
    """
    return user_has_functionality(user, codename, allow_superuser=True)


@register.filter(name='has_functionality_strict')
def has_functionality_strict(user, codename):
    """
    Strictly check if a user has the given functionality explicitly assigned (no Super Admin bypass).
    """
    return user_has_functionality(user, codename, allow_superuser=False)
