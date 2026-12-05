"""Formulaires de l'espace fournisseuse : libellés en anglais et chinois simplifié.

La fournisseuse ne voit jamais les prix de vente ni les clients : seuls les champs
de sa saisie (nom d'origine, prix en CNY, données physiques, stock) sont exposés.
"""

from django import forms
from django.contrib.auth.forms import AuthenticationForm
from django.forms import inlineformset_factory

from apps.catalogue.models import Product, ProductVariant
from apps.comptes.models import User

MAX_PHOTOS = 8


class SupplierLoginForm(AuthenticationForm):
    username = forms.CharField(label="Phone · 手机号", max_length=20)
    password = forms.CharField(label="Password · 密码", strip=False, widget=forms.PasswordInput)

    error_messages = {
        "invalid_login": "Wrong phone or password. · 手机号或密码错误。",
        "inactive": "This account is disabled. · 此账户已停用。",
    }

    def confirm_login_allowed(self, user):
        super().confirm_login_allowed(user)
        # Même message qu'un mauvais mot de passe : un message propre aux comptes non
        # fournisseuse confirmerait à un attaquant que le mot de passe d'un admin est juste.
        if user.role != User.Role.SUPPLIER:
            raise forms.ValidationError(self.error_messages["invalid_login"], code="invalid_login")


class ProductForm(forms.ModelForm):
    class Meta:
        model = Product
        fields = [
            "name_original",
            "description_original",
            "price_cny",
            "weight_kg",
            "length_cm",
            "width_cm",
            "height_cm",
            "min_order_qty",
            "stock",
        ]
        labels = {
            "name_original": "Product name · 产品名称",
            "description_original": "Description · 产品描述",
            "price_cny": "Purchase price (CNY) · 采购价（元）",
            "weight_kg": "Weight per unit (kg) · 单件重量（公斤）",
            "length_cm": "Length (cm) · 长",
            "width_cm": "Width (cm) · 宽",
            "height_cm": "Height (cm) · 高",
            "min_order_qty": "Minimum order (pcs) · 起订量",
            "stock": "Available stock (pcs) · 库存",
        }
        widgets = {"description_original": forms.Textarea(attrs={"rows": 5})}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for name in ("length_cm", "width_cm", "height_cm"):
            self.fields[name].required = True
        self.fields["min_order_qty"].min_value = 1
        for field in self.fields.values():
            field.widget.attrs.setdefault("class", "field")


class StockForm(forms.ModelForm):
    class Meta:
        model = Product
        fields = ["stock"]
        labels = {"stock": "Stock · 库存"}


VariantFormSet = inlineformset_factory(
    Product,
    ProductVariant,
    fields=["label_original", "price_cny", "stock"],
    labels={
        "label_original": "Option (color, size…) · 规格",
        "price_cny": "Own price CNY (optional) · 单独价格",
        "stock": "Stock · 库存",
    },
    extra=3,
    can_delete=True,
    max_num=30,
)


class ImportForm(forms.Form):
    file = forms.FileField(label="Excel file (.xlsx) · Excel 文件")

    def clean_file(self):
        f = self.cleaned_data["file"]
        if not f.name.lower().endswith(".xlsx"):
            raise forms.ValidationError("Please upload an .xlsx file. · 请上传 .xlsx 文件。")
        if f.size > 5 * 1024 * 1024:
            raise forms.ValidationError("File too large (5 MB max). · 文件过大（最大 5 MB）。")
        return f
