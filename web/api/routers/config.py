"""Config API router — manage providers, models, and roles."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException

from web.api.auth import verify_api_key
from web.api.deps import load_config_data, save_config_data
from web.api.models import ModelConfig, ProviderConfig, RoleConfig

router = APIRouter(tags=["config"])


# ── Full config ──────────────────────────────────────────────────────


@router.get("")
async def get_config(
    _key: str | None = Depends(verify_api_key),
) -> dict[str, Any]:
    """Get the full committee configuration."""
    return load_config_data()


@router.put("")
async def update_config(
    config: dict[str, Any],
    _key: str | None = Depends(verify_api_key),
) -> dict[str, str]:
    """Replace the full committee configuration."""
    save_config_data(config)
    return {"status": "saved"}


# ── Providers ────────────────────────────────────────────────────────


@router.get("/providers")
async def list_providers(
    _key: str | None = Depends(verify_api_key),
) -> dict[str, Any]:
    """List all configured providers."""
    config = load_config_data()
    return config.get("providers", {})


@router.post("/providers/{name}")
async def create_provider(
    name: str,
    provider: ProviderConfig,
    _key: str | None = Depends(verify_api_key),
) -> dict[str, str]:
    """Create a new provider."""
    config = load_config_data()
    providers = config.setdefault("providers", {})
    if name in providers:
        raise HTTPException(status_code=409, detail=f"Provider {name} already exists")
    providers[name] = provider.model_dump(exclude_defaults=True)
    save_config_data(config)
    return {"status": "created", "name": name}


@router.put("/providers/{name}")
async def update_provider(
    name: str,
    provider: ProviderConfig,
    _key: str | None = Depends(verify_api_key),
) -> dict[str, str]:
    """Update an existing provider."""
    config = load_config_data()
    providers = config.get("providers", {})
    if name not in providers:
        raise HTTPException(status_code=404, detail=f"Provider {name} not found")
    providers[name] = provider.model_dump(exclude_defaults=True)
    save_config_data(config)
    return {"status": "updated", "name": name}


@router.delete("/providers/{name}")
async def delete_provider(
    name: str,
    _key: str | None = Depends(verify_api_key),
) -> dict[str, str]:
    """Delete a provider."""
    config = load_config_data()
    providers = config.get("providers", {})
    if name not in providers:
        raise HTTPException(status_code=404, detail=f"Provider {name} not found")
    del providers[name]
    save_config_data(config)
    return {"status": "deleted", "name": name}


# ── Models ───────────────────────────────────────────────────────────


@router.get("/models")
async def list_models(
    _key: str | None = Depends(verify_api_key),
) -> dict[str, Any]:
    """List all configured models."""
    config = load_config_data()
    return config.get("models", {})


@router.post("/models/{name}")
async def create_model(
    name: str,
    model: ModelConfig,
    _key: str | None = Depends(verify_api_key),
) -> dict[str, str]:
    """Create a new model."""
    config = load_config_data()
    models = config.setdefault("models", {})
    if name in models:
        raise HTTPException(status_code=409, detail=f"Model {name} already exists")
    models[name] = model.model_dump(exclude_defaults=True)
    save_config_data(config)
    return {"status": "created", "name": name}


@router.put("/models/{name}")
async def update_model(
    name: str,
    model: ModelConfig,
    _key: str | None = Depends(verify_api_key),
) -> dict[str, str]:
    """Update an existing model."""
    config = load_config_data()
    models = config.get("models", {})
    if name not in models:
        raise HTTPException(status_code=404, detail=f"Model {name} not found")
    models[name] = model.model_dump(exclude_defaults=True)
    save_config_data(config)
    return {"status": "updated", "name": name}


@router.delete("/models/{name}")
async def delete_model(
    name: str,
    _key: str | None = Depends(verify_api_key),
) -> dict[str, str]:
    """Delete a model."""
    config = load_config_data()
    models = config.get("models", {})
    if name not in models:
        raise HTTPException(status_code=404, detail=f"Model {name} not found")
    del models[name]
    save_config_data(config)
    return {"status": "deleted", "name": name}


# ── Roles ────────────────────────────────────────────────────────────


@router.get("/roles")
async def list_roles(
    _key: str | None = Depends(verify_api_key),
) -> dict[str, Any]:
    """List all configured roles."""
    config = load_config_data()
    return config.get("roles", {})


@router.post("/roles/{role_id}")
async def create_role(
    role_id: str,
    role: RoleConfig,
    _key: str | None = Depends(verify_api_key),
) -> dict[str, str]:
    """Create a new role."""
    config = load_config_data()
    roles = config.setdefault("roles", {})
    if role_id in roles:
        raise HTTPException(status_code=409, detail=f"Role {role_id} already exists")
    roles[role_id] = role.model_dump(exclude_defaults=True)
    save_config_data(config)
    return {"status": "created", "role_id": role_id}


@router.put("/roles/{role_id}")
async def update_role(
    role_id: str,
    role: RoleConfig,
    _key: str | None = Depends(verify_api_key),
) -> dict[str, str]:
    """Update an existing role."""
    config = load_config_data()
    roles = config.get("roles", {})
    if role_id not in roles:
        raise HTTPException(status_code=404, detail=f"Role {role_id} not found")
    roles[role_id] = role.model_dump(exclude_defaults=True)
    save_config_data(config)
    return {"status": "updated", "role_id": role_id}


@router.delete("/roles/{role_id}")
async def delete_role(
    role_id: str,
    _key: str | None = Depends(verify_api_key),
) -> dict[str, str]:
    """Delete a role."""
    config = load_config_data()
    roles = config.get("roles", {})
    if role_id not in roles:
        raise HTTPException(status_code=404, detail=f"Role {role_id} not found")
    del roles[role_id]
    save_config_data(config)
    return {"status": "deleted", "role_id": role_id}
