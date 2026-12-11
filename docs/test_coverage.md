# API test coverage: endpoint × method × role

Requirement: [#34](https://github.com/faresalawneh/LLM-Graduation-Project/issues/34) (course Guide §2.2). Routes and access rules come from `api/app.py`
([api/app.py:120](../api/app.py#L120) onwards) and the role check in [api/auth.py:126](../api/auth.py#L126); admin passes every role check.

**How this table was made.** The pytest entries were checked against a recorded run of
`api/test_app.py` and `api/test_auth.py` on `main` @ `cf1f683`: each listed test really sent that request
with that role and got that status (56 entries verified). Postman entries are read from
`api/postman/llm-observability-api.postman_collection.json` (32 requests); CI runs the collection with
Newman ([.github/workflows/main.yml:31](../.github/workflows/main.yml#L31)).

**Result:** 11 routes × 3 callers = 33 cells: 2 not applicable, **26 covered**, **5 gaps**.

| Route (code) | Caller | Covered by | pytest | Postman |
|---|---|---|---|---|
| `POST /auth/token` [api/app.py:120](../api/app.py#L120) (public) | no token (credentials in the form) | both | `test_login_success` [api/test_app.py:51](../api/test_app.py#L51) → 200<br>`test_login_wrong_password` [api/test_app.py:65](../api/test_app.py#L65) → 401<br>`test_login_unknown_user` [api/test_app.py:73](../api/test_app.py#L73) → 401<br>`test_disabled_account_cannot_log_in` [api/test_auth.py:200](../api/test_auth.py#L200) → 401 | `1. Auth` / `Login as admin` → 200<br>`1. Auth` / `Login as viewer` → 200<br>`1. Auth` / `Login with wrong password` → 401 |
| `POST /auth/token` [api/app.py:120](../api/app.py#L120) | viewer (token) | n/a | n/a: takes a username and password, not a token | n/a |
| `POST /auth/token` [api/app.py:120](../api/app.py#L120) | admin (token) | n/a | n/a: takes a username and password, not a token | n/a |
| `GET /` [api/app.py:134](../api/app.py#L134) (public) | no token | **GAP** | — | — |
| `GET /` [api/app.py:134](../api/app.py#L134) (public) | viewer | **GAP** | — | — |
| `GET /` [api/app.py:134](../api/app.py#L134) (public) | admin | **GAP** | — | — |
| `GET /health` [api/app.py:139](../api/app.py#L139) (public) | no token | both | `test_access_matrix[GET /health-anonymous]` [api/test_auth.py:145](../api/test_auth.py#L145) → 200<br>`test_health` [api/test_app.py:44](../api/test_app.py#L44) → 200 | `2. Public` / `Health` → 200 |
| `GET /health` [api/app.py:139](../api/app.py#L139) (public) | viewer | **GAP** | — | — |
| `GET /health` [api/app.py:139](../api/app.py#L139) (public) | admin | **GAP** | — | — |
| `GET /metrics/summary` [api/app.py:145](../api/app.py#L145) (any valid token) | no token | both | `test_access_matrix[GET /metrics/summary-anonymous]` [api/test_auth.py:145](../api/test_auth.py#L145) → 401<br>`test_protected_endpoint_no_token` [api/test_app.py:81](../api/test_app.py#L81) → 401 | `5. Unauthenticated` / `Metrics summary without token` → 401 |
| `GET /metrics/summary` [api/app.py:145](../api/app.py#L145) (any valid token) | viewer | both | `test_access_matrix[GET /metrics/summary-viewer]` [api/test_auth.py:145](../api/test_auth.py#L145) → 200<br>`test_viewer_can_access_metrics` [api/test_app.py:95](../api/test_app.py#L95) → 200 | `4. Viewer (RBAC)` / `Metrics summary` → 200 |
| `GET /metrics/summary` [api/app.py:145](../api/app.py#L145) (any valid token) | admin | both | `test_access_matrix[GET /metrics/summary-admin]` [api/test_auth.py:145](../api/test_auth.py#L145) → 200<br>`test_metrics_summary_returns_expected_keys` [api/test_app.py:129](../api/test_app.py#L129) → 200<br>`test_metrics_summary_has_steady_and_burst` [api/test_app.py:139](../api/test_app.py#L139) → 200<br>`test_metrics_summary_prometheus_down` [api/test_app.py:147](../api/test_app.py#L147) → 200 | `3. Admin` / `Metrics summary` → 200 |
| `GET /gpu` [api/app.py:163](../api/app.py#L163) (admin only) | no token | both | `test_access_matrix[GET /gpu-anonymous]` [api/test_auth.py:145](../api/test_auth.py#L145) → 401 | `5. Unauthenticated` / `GPU stats without token` → 401 |
| `GET /gpu` [api/app.py:163](../api/app.py#L163) (admin only) | viewer | both | `test_access_matrix[GET /gpu-viewer]` [api/test_auth.py:145](../api/test_auth.py#L145) → 403<br>`test_viewer_cannot_access_gpu` [api/test_app.py:104](../api/test_app.py#L104) → 403 | `4. Viewer (RBAC)` / `GPU stats (forbidden)` → 403 |
| `GET /gpu` [api/app.py:163](../api/app.py#L163) (admin only) | admin | both | `test_access_matrix[GET /gpu-admin]` [api/test_auth.py:145](../api/test_auth.py#L145) → 200<br>`test_admin_can_access_gpu` [api/test_app.py:122](../api/test_app.py#L122) → 200<br>`test_gpu_returns_expected_keys` [api/test_app.py:156](../api/test_app.py#L156) → 200 | `3. Admin` / `GPU stats` → 200 |
| `GET /vllm` [api/app.py:173](../api/app.py#L173) (admin only) | no token | both | `test_access_matrix[GET /vllm-anonymous]` [api/test_auth.py:145](../api/test_auth.py#L145) → 401 | `5. Unauthenticated` / `vLLM stats without token` → 401 |
| `GET /vllm` [api/app.py:173](../api/app.py#L173) (admin only) | viewer | both | `test_access_matrix[GET /vllm-viewer]` [api/test_auth.py:145](../api/test_auth.py#L145) → 403<br>`test_viewer_cannot_access_vllm` [api/test_app.py:113](../api/test_app.py#L113) → 403 | `4. Viewer (RBAC)` / `vLLM stats (forbidden)` → 403 |
| `GET /vllm` [api/app.py:173](../api/app.py#L173) (admin only) | admin | both | `test_access_matrix[GET /vllm-admin]` [api/test_auth.py:145](../api/test_auth.py#L145) → 200<br>`test_vllm_returns_expected_keys` [api/test_app.py:168](../api/test_app.py#L168) → 200 | `3. Admin` / `vLLM stats` → 200 |
| `POST /thresholds` [api/app.py:184](../api/app.py#L184) (any valid token) | no token | both | `test_access_matrix[POST /thresholds-anonymous]` [api/test_auth.py:145](../api/test_auth.py#L145) → 401<br>`test_thresholds_require_auth` [api/test_app.py:207](../api/test_app.py#L207) → 401 | `5. Unauthenticated` / `Create threshold without token` → 401 |
| `POST /thresholds` [api/app.py:184](../api/app.py#L184) (any valid token) | viewer | both | `test_access_matrix[POST /thresholds-viewer]` [api/test_auth.py:145](../api/test_auth.py#L145) → 201<br>`test_create_threshold` [api/test_app.py:214](../api/test_app.py#L214) → 201 | `4. Viewer (RBAC)` / `Create threshold` → 201 |
| `POST /thresholds` [api/app.py:184](../api/app.py#L184) (any valid token) | admin | both | `test_access_matrix[POST /thresholds-admin]` [api/test_auth.py:145](../api/test_auth.py#L145) → 201<br>`test_create_threshold_invalid_metric` [api/test_app.py:224](../api/test_app.py#L224) → 422<br>`test_create_threshold_missing_field` [api/test_app.py:229](../api/test_app.py#L229) → 422 | `3. Admin` / `Create threshold` → 201<br>`3. Admin` / `Create threshold (invalid metric)` → 422 |
| `GET /thresholds` [api/app.py:198](../api/app.py#L198) (any valid token) | no token | both | `test_access_matrix[GET /thresholds-anonymous]` [api/test_auth.py:145](../api/test_auth.py#L145) → 401<br>`test_thresholds_require_auth` [api/test_app.py:207](../api/test_app.py#L207) → 401 | `5. Unauthenticated` / `List thresholds without token` → 401 |
| `GET /thresholds` [api/app.py:198](../api/app.py#L198) (any valid token) | viewer | both | `test_access_matrix[GET /thresholds-viewer]` [api/test_auth.py:145](../api/test_auth.py#L145) → 200<br>`test_list_and_get_threshold` [api/test_app.py:234](../api/test_app.py#L234) → 200 | `4. Viewer (RBAC)` / `List thresholds` → 200 |
| `GET /thresholds` [api/app.py:198](../api/app.py#L198) (any valid token) | admin | both | `test_access_matrix[GET /thresholds-admin]` [api/test_auth.py:145](../api/test_auth.py#L145) → 200 | `3. Admin` / `List thresholds` → 200 |
| `GET /thresholds/{id}` [api/app.py:203](../api/app.py#L203) (any valid token) | no token | pytest only | `test_access_matrix[GET /thresholds/{id}-anonymous]` [api/test_auth.py:145](../api/test_auth.py#L145) → 401 | — |
| `GET /thresholds/{id}` [api/app.py:203](../api/app.py#L203) (any valid token) | viewer | both | `test_access_matrix[GET /thresholds/{id}-viewer]` [api/test_auth.py:145](../api/test_auth.py#L145) → 200<br>`test_list_and_get_threshold` [api/test_app.py:234](../api/test_app.py#L234) → 200 | `4. Viewer (RBAC)` / `Get threshold` → 200 |
| `GET /thresholds/{id}` [api/app.py:203](../api/app.py#L203) (any valid token) | admin | both | `test_access_matrix[GET /thresholds/{id}-admin]` [api/test_auth.py:145](../api/test_auth.py#L145) → 200<br>`test_get_threshold_not_found` [api/test_app.py:244](../api/test_app.py#L244) → 404 | `3. Admin` / `Get threshold` → 200<br>`3. Admin` / `Get deleted threshold` → 404 |
| `PUT /thresholds/{id}` [api/app.py:213](../api/app.py#L213) (admin only) | no token | pytest only | `test_access_matrix[PUT /thresholds/{id}-anonymous]` [api/test_auth.py:145](../api/test_auth.py#L145) → 401<br>`test_thresholds_require_auth` [api/test_app.py:207](../api/test_app.py#L207) → 401 | — |
| `PUT /thresholds/{id}` [api/app.py:213](../api/app.py#L213) (admin only) | viewer | both | `test_access_matrix[PUT /thresholds/{id}-viewer]` [api/test_auth.py:145](../api/test_auth.py#L145) → 403<br>`test_viewer_cannot_update_threshold` [api/test_app.py:262](../api/test_app.py#L262) → 403 | `4. Viewer (RBAC)` / `Update threshold (forbidden)` → 403 |
| `PUT /thresholds/{id}` [api/app.py:213](../api/app.py#L213) (admin only) | admin | both | `test_access_matrix[PUT /thresholds/{id}-admin]` [api/test_auth.py:145](../api/test_auth.py#L145) → 200<br>`test_admin_can_update_threshold` [api/test_app.py:248](../api/test_app.py#L248) → 200<br>`test_update_threshold_not_found` [api/test_app.py:268](../api/test_app.py#L268) → 404 | `3. Admin` / `Update threshold` → 200 |
| `DELETE /thresholds/{id}` [api/app.py:227](../api/app.py#L227) (admin only) | no token | pytest only | `test_access_matrix[DELETE /thresholds/{id}-anonymous]` [api/test_auth.py:145](../api/test_auth.py#L145) → 401<br>`test_thresholds_require_auth` [api/test_app.py:207](../api/test_app.py#L207) → 401 | — |
| `DELETE /thresholds/{id}` [api/app.py:227](../api/app.py#L227) (admin only) | viewer | both | `test_access_matrix[DELETE /thresholds/{id}-viewer]` [api/test_auth.py:145](../api/test_auth.py#L145) → 403<br>`test_viewer_cannot_delete_threshold` [api/test_app.py:280](../api/test_app.py#L280) → 403 | `4. Viewer (RBAC)` / `Delete threshold (forbidden)` → 403 |
| `DELETE /thresholds/{id}` [api/app.py:227](../api/app.py#L227) (admin only) | admin | both | `test_access_matrix[DELETE /thresholds/{id}-admin]` [api/test_auth.py:145](../api/test_auth.py#L145) → 204<br>`test_admin_can_delete_threshold` [api/test_app.py:273](../api/test_app.py#L273) → 204<br>`test_delete_threshold_not_found` [api/test_app.py:287](../api/test_app.py#L287) → 404 | `3. Admin` / `Delete threshold` → 204<br>`3. Admin` / `Delete missing threshold` → 404<br>`4. Viewer (RBAC)` / `Cleanup: admin deletes viewer's threshold` → 204 |

## Gaps (no test in pytest or Postman)

- `GET /` as **no token**
- `GET /` as **viewer**
- `GET /` as **admin**
- `GET /health` as **viewer**
- `GET /health` as **admin**

All gaps are on the two public routes, where the access rule does not depend on the caller.

- The matrix test has `viewer` and `admin` cases for `GET /health`, but for a public route it sends **no
  token** ([api/test_auth.py:147](../api/test_auth.py#L147)), so those two cells are not exercised with a token.
- `GET /` is excluded from the schema ([api/app.py:134](../api/app.py#L134)), so the matrix, which is checked against the schema routes, does not include it.

FastAPI's built-in pages are not in the table: `/openapi.json` is requested without a token by pytest, and
Postman requests `/docs` and `/openapi.json` without a token.

## Rejected-token cases (all expect 401)

- `test_protected_endpoint_bad_token` [api/test_app.py:86](../api/test_app.py#L86)
- `test_expired_token_rejected` [api/test_auth.py:59](../api/test_auth.py#L59)
- `test_token_signed_with_other_key_rejected` [api/test_auth.py:64](../api/test_auth.py#L64)
- `test_payload_tampered_viewer_to_admin_rejected` [api/test_auth.py:69](../api/test_auth.py#L69)
- `test_signature_tampered_rejected` [api/test_auth.py:78](../api/test_auth.py#L78)
- `test_alg_none_rejected` [api/test_auth.py:84](../api/test_auth.py#L84)
- `test_bad_claims_rejected` [api/test_auth.py:98](../api/test_auth.py#L98)
- `test_malformed_authorization_header_rejected` [api/test_auth.py:107](../api/test_auth.py#L107)
- Postman: `5. Unauthenticated` / `Metrics summary with forged token` → 401

One of these, `test_signature_tampered_rejected`, **used to fail about 1 time in 16; fixed by
[PR #69](https://github.com/faresalawneh/LLM-Graduation-Project/pull/69) (merge `da846af`)**. Before
the fix it changed the token's last character to `A`, or to `B` if it already was `A`; in the second case
only unused padding bits changed, the signature bytes stayed identical and the token stayed valid
(reproduced: 1,248 of 20,000 tokens accepted, 6.24%, all ending in `A`; changing the first signature
character was rejected in 20,000 of 20,000). It failed in a CI run on 2026-11-28
([run](https://github.com/faresalawneh/LLM-Graduation-Project/actions/runs/46183015799)) and in the
recorded run for this table. This was a flaw in the test, not an accepted forged token. Since PR #69 the
test changes the first signature character instead ([api/test_auth.py:78-81](../api/test_auth.py#L78-L81)).

## #26 statement on test coverage

[@aboodtahat on #26](https://github.com/faresalawneh/LLM-Graduation-Project/issues/26#issuecomment-7225651784) (2026-11-27) wrote:

> - New in #26 (`api/test_auth.py`, 46 tests): expired token, token signed with another key, payload edited viewer→admin, edited signature, `alg: none`, missing/unknown `sub`/`role` claims, malformed Authorization header (all → 401), plus every endpoint tested as no token, viewer and admin, and a test that fails if the README role table drifts from the routes.

**The claim "every endpoint tested as no token, viewer and admin" is not true for 5 cells:**
`GET /` as no token, as viewer and as admin, and `GET /health` as viewer and as admin. No pytest test and no
Postman request covers them.

The same comment also says "you don't need to write any 401/403 tests in #34. They are all covered". The table agrees with that for
every protected route: each has its 401 case, and each admin-only route has its viewer 403 case. The 5 cells
are on public routes, where no 401 or 403 is expected.
