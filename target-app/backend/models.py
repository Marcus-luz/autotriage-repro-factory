"""Pydantic v2 contracts for the target Mini E-Commerce API."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field


class Product(BaseModel):
    id: int
    name: str
    description: str
    category: str
    price: float
    stock: int


class CartItemCreate(BaseModel):
    product_id: int
    quantity: int = Field(default=1, ge=1, le=99)


class CartItemResponse(BaseModel):
    id: int
    product_id: int
    name: str
    unit_price: float
    quantity: int
    line_total: float


class AppliedCoupon(BaseModel):
    id: int
    code: str
    discount_amount: float
    applied_at: str


class CartSummary(BaseModel):
    items: list[CartItemResponse]
    applied_coupons: list[AppliedCoupon]
    subtotal: float
    discount_total: float
    total: float


class CouponApplyRequest(BaseModel):
    code: str = Field(min_length=1, max_length=32)


class AddressUpdateRequest(BaseModel):
    street: str = Field(min_length=1, max_length=120)
    number: str = Field(min_length=1, max_length=20)
    city: str = Field(min_length=1, max_length=80)
    state: str = Field(min_length=2, max_length=2)
    zip_code: str = Field(min_length=5, max_length=16)


class UserProfileResponse(BaseModel):
    full_name: str
    email: str
    street: str
    number: str
    city: str
    state: str
    zip_code: str


PaymentMethod = Literal["pix", "credit_card", "boleto"]


class CheckoutRequest(BaseModel):
    payment_method: PaymentMethod


class OrderResponse(BaseModel):
    id: int
    payment_method: PaymentMethod
    subtotal: float
    discount_total: float
    total: float
    status: str
    pix_code: str | None = None
    created_at: str
