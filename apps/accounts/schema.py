"""drf-spectacular auth extensions so our Bearer token schemes appear in the
OpenAPI spec (and to resolve the 'could not resolve authenticator' warnings)."""
from drf_spectacular.extensions import OpenApiAuthenticationExtension


class StaffTokenScheme(OpenApiAuthenticationExtension):
    target_class = "apps.accounts.auth.StaffTokenAuthentication"
    name = "staffBearer"

    def get_security_definition(self, auto_schema):
        return {"type": "http", "scheme": "bearer", "bearerFormat": "opaque"}


class CustomerTokenScheme(OpenApiAuthenticationExtension):
    target_class = "apps.accounts.auth.CustomerTokenAuthentication"
    name = "customerBearer"

    def get_security_definition(self, auto_schema):
        return {"type": "http", "scheme": "bearer", "bearerFormat": "opaque"}
