"""{% unread_messages as n %} : messages non lus de la personne connectée (lot 8)."""

from django import template

register = template.Library()


@register.simple_tag(takes_context=True)
def unread_messages(context):
    request = context.get("request")
    if request is None or not request.user.is_authenticated:
        return 0
    from apps.notifications.services import unread

    return unread(request.user)
