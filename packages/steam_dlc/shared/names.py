"""Pass optional catalog labels only when the active Core supports them."""


def resource_labels(resources, purpose, public_item_key=None):
    if getattr(resources, "supports_resource_labels", False) is True:
        return {"purpose": purpose, "public_item_key": public_item_key}
    return {}
