from django import forms, template


register = template.Library()


@register.filter
def invalid_fields(form):
    return [field for field in form.visible_fields() if field.errors]


@register.simple_tag
def form_widget(field):
    widget = field.field.widget
    control_class = 'form-select' if isinstance(widget, forms.Select) else 'form-control'
    classes = [widget.attrs.get('class', ''), control_class]
    if field.errors:
        classes.append('is-invalid')
    return field.as_widget(attrs={'class': ' '.join(filter(None, classes))})
