"""Aggregated v1 API router."""

from fastapi import APIRouter

from erp_agent.api.v1 import (
    agents,
    connectors,
    customers,
    dashboard,
    drafts,
    health,
    inventory,
    learning,
    media,
    orders,
    reviews,
    skus,
    uia_watch,
)

v1_router = APIRouter(prefix="/api/v1")
v1_router.include_router(health.router)
v1_router.include_router(dashboard.router)
v1_router.include_router(connectors.router)
v1_router.include_router(skus.router)
v1_router.include_router(customers.router)
v1_router.include_router(inventory.router)
v1_router.include_router(orders.router)
v1_router.include_router(media.router)
v1_router.include_router(agents.router)
v1_router.include_router(learning.router)
v1_router.include_router(reviews.router)
v1_router.include_router(drafts.router)
v1_router.include_router(uia_watch.router)
