# API Guidelines

- All protected requests must include the `Authorization: Bearer` header and the tenant header defined by `TENANT_HEADER`.
- Responses use snake_case fields and wrap errors using the application error format `{code, message, details?}`.
- Pagination uses `limit` and `cursor` query parameters; cursors are opaque UUID strings.
- Optimistic concurrency uses the `version` field; clients provide the current version on updates.
- OpenAPI schema is exported to `docs/openapi/schema.json` via `make export-openapi`.

- DELETE operations mark resources with `deleted_at` and omit them from standard queries.
- Auth endpoints: POST /api/v1/auth/login (returns bearer token), POST /api/v1/auth/register (ADMIN only), POST /api/v1/auth/change-password (self).

## Roles and money

- The permissions live in `src/domain/value_objects/role.py`. The table per role is at the top of Swagger (`/docs`), generated from that file by `src/interfaces/http/api_docs.py`.
- Check the permission by action (`context.role.can_see_money()`), not by comparing roles. A refused role gets 403.
- The farm's money is for ADMIN only. When a response carries it next to other data, pass it through `hide_money` (`src/interfaces/http/money.py`), which sets those fields to `null`. Add new money fields to `MONEY_FIELDS`.
- Notifications follow the same rule: amounts only go to the roles that may see them.
- After changing an endpoint, run `make export-openapi`.
