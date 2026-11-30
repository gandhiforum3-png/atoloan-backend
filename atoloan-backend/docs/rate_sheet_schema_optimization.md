# Rate Sheet Schema Optimization — Recommendations

**Status:** Phase 1 (correctness fixes) implemented 2026-08-02. Phase 2 (standardization: #6, #7, #8, #9, #10) implemented 2026-08-03. Phase 6 (matching algorithm) mostly done 2026-08-03, ahead of Phases 3–5: #27, #28, #29, #30 implemented — see [Implementation Log](#implementation-log). Only #31 (staleness/`is_active`) remains in Phase 6. Phases 3–5 (#5, #11–#17, #19, #21–#26) not started. Note: #27–#30 are implemented and tested in `bank_finder.py`, but `findback.py` only feeds it real `ltv_ratio` today — the applicant-facing inputs for the rest (autopay/membership/vehicle year/mileage/desired term) don't exist in the frontend yet.
**Date:** 2026-08-03 (last updated)
**Scope:** `app/models/rate_sheet.py`, `app/services/rate_sheet_parser.py`, and downstream consumers (`app/services/bank_finder.py`)
**Goal:** Extract rate sheet data with the right types/structure to support credit-worthiness / best-offer scoring across banks, not just raw document capture.

## Context

The current pipeline (`rate_sheet_parser.py`) uses LangChain + `ChatAnthropic` with `.with_structured_output()` across 7 section-specific extractors, assembled into `CreditUnionRateSheet` (`app/models/rate_sheet.py`). It was built to faithfully capture document content. Nearly every field is `Optional[str]`, including numeric values like rate, DTI, and LTV — which forces ad-hoc string parsing downstream (e.g. `bank_finder.py` does `.replace('%', '')` and a `<=1 → treat as fraction` heuristic for DTI at query time).

This doc captures what's implemented today vs. what should change to support cross-bank credibility/eligibility scoring reliably.

## Recommendations

| # | Status | Area / Field | Current Implementation | Recommended Change | Why It Matters |
|---|---|---|---|---|---|
| 1 | ✅ Done | `TermOption.rate` | ~~`str` (e.g. `"5.25%"`), re-parsed with `.replace('%','')` at query time in `bank_finder.py`~~ | Added `rate_value: float` (derived automatically from `rate` via a Pydantic `model_validator`, not asked of the LLM), wired through `credit_union_mutations.py`, `credit_union_retrieval.py`, DB migration, and `bank_finder._find_best_rate` (now sorts on `rate_value` instead of lexicographically sorting the `rate` TEXT column) | Numeric comparison/ranking needs real numbers, not ad-hoc string parsing scattered across the codebase |
| 2 | ✅ Done | `CreditUnionInfo.maximum_debt_to_income_ratio` | ~~`str`, parsed at runtime with a `<=1 → treat as fraction, else %` heuristic~~ | Added `maximum_debt_to_income_ratio_value: float`, derived automatically; `bank_finder.py`'s DTI filter now prefers this column over re-parsing text | Removes fragile runtime guessing; consistent scale across all banks |
| 3 | ✅ Done | `LTVDetails.base_ltv` / `max_ltv` | ~~`str` (e.g. `"125%"`)~~ | Added `base_ltv_value` / `max_ltv_value: float`, derived automatically, wired through mutations/retrieval/migration | Needed to compute loan-to-value risk numerically |
| 4 | ✅ Done | `LoanProgram.mileage_limit` | ~~`str`~~ | Added `mileage_limit_value: int`, derived automatically, wired through mutations/retrieval/migration | Needed for numeric vehicle-eligibility filtering |
| 5 | ⬜ Not started | Numeric fields generally (credit scores, loan amounts, rate, DTI, LTV) | No bounds — any LLM output accepted as-is | Add `Field` constraints (e.g. credit score 300–850, rate/DTI/LTV 0–100, loan amounts ≥0) | Guards against silent hallucinated values flowing into a lending decision |
| 6 | ✅ Done | `Guidelines.credit_bureau_used` | ~~Free text (e.g. "Experian FICO 8")~~ | Added `credit_bureau: Literal["Experian","Equifax","TransUnion","Unspecified"]` and `credit_score_model: Literal["FICO_8","FICO_9","FICO_Auto_2","FICO_Auto_8","FICO_Auto_9","VantageScore_4","VantageScore_Unspecified","Other","Unspecified"]` alongside the raw `credit_bureau_used`, LLM-classified per the evidence-based taxonomy above, wired through `bank_info.credit_bureau`/`credit_score_model` (mutations/retrieval/migration) | Scores aren't directly comparable across bureaus/models — needed before ranking banks for the same applicant |
| 7 | ✅ Done | `AvailableDiscount.value_type`, `Fee.value_type` | ~~Free `str`, only constrained by prompt wording~~ | Changed to `Optional[Literal["percentage","fixed_amount"]]` on `AvailableDiscount`, `AvailableRateAdjustment`, and `Fee` — now enforced by the LLM function-calling schema, not just prompt wording | Prevents drift ("fixed amount", "flat fee", "Percentage") that breaks downstream aggregation |
| 8 | ✅ Done | `LoanProgram.vehicle_type` | ~~Free `str` ("New"/"Used"/variants)~~ | Changed to `Optional[Literal["New","Used","Certified Pre-Owned"]]`. Evidence: "New"/"Used" ubiquitous; "CPO" confirmed via COMMUNITY FIRST CU ("& CPO Units"). Auto-only per confirmed scope — prompt explicitly tells the LLM to leave `vehicle_type` null rather than force-fit for motorcycle/RV/boat programs (COASTHLLS FCU) | Standardizes a field that's currently ignored/unreliable for matching |
| 9 | ✅ Done | `LoanTier.tier_name` | ~~Free text label, no cross-bank ordering~~ | Added `tier_rank: int` (1 = best), computed deterministically (not LLM-derived) by a `LoanProgram` model_validator that sorts sibling tiers by `min_credit_score` descending — no prompt change needed, wired through mutations/retrieval/migration | Enables ordinal sorting of tiers across banks with different naming |
| 10 | ✅ Done | `Fee.type` | ~~Free text, every bank names fees differently~~ | Added `fee_category: Literal["gap_insurance","extended_warranty","dealer_flat","documentation","origination","other"]` alongside raw `type`, LLM-classified per the evidence-based taxonomy above, wired through `rate_policy_items.fee_category` (mutations/retrieval/migration) | Needed to roll fees into comparable all-in-cost buckets across lenders |
| 11 | ⬜ Not started | Rate representation | Only nominal `rate` captured | Add distinct `apr` field where the source states it separately | Nominal rate ≠ APR; conflating them biases "best rate" comparisons |
| 12 | ⬜ Not started | `TermOption.term_in_months` | Ranges (e.g. "61–72mo") collapsed to a single max value, per current prompt instruction | `term_min_in_months` / `term_max_in_months` | Current logic silently discards the lower bound — real information loss |
| 13 | ⬜ Not started | Down payment | Not captured anywhere | Add `minimum_down_payment` / `minimum_down_payment_pct` | Major lever in auto-loan risk assessment, currently a total gap |
| 14 | ⬜ Not started | Derogatory event rules | Buried in free-text `underwriting_rules` | Structured `months_since_bankruptcy_required: int`, `months_since_repo_required: int` | Credibility scoring needs these as filterable numbers, not prose |
| 15 | ⬜ Not started | Co-borrower/household income | Only `is_cosigner_allowed: bool` exists | Add structured co-borrower income handling (e.g. `cosigner_income_counted: bool`, notes) | Affects DTI/eligibility calculations, currently unmodeled |
| 16 | ⬜ Not started | `out_region_list` | Flat list mixing county and state names | Structured region entries with explicit `state` per county (or state-level field) | County names collide across states ("Washington County" exists in many states) — real correctness bug |
| 17 | ⬜ Not started | Provenance / audit trail | No confidence or source-snippet metadata per extracted section | Add per-section confidence and/or verbatim snippet reference | Needed for human audit of any number feeding a lending decision |
| 18 | ✅ Done | `current_year` default in parser | ~~Hardcoded `int = 2025`; `/ratesheetuploader` calls the parser without passing it, so it silently uses 2025~~ | Changed all three defaults (`parse_rate_sheet_from_markdown`, `extract_all_loan_programs`, `extract_single_loan_program`) to `Optional[int] = None`, resolved via `date.today().year` at call time; also fixed the `/parse-rate-sheet-markdown` router's stale `2026` fallback the same way | Confirmed bug — age-based model-year ranges ("< 2 Years" etc.) were off by a year for uploads through `/ratesheetuploader` |
| 19 | ⬜ Guideline only | Credibility score itself | N/A — not part of schema today | Keep out of `rate_sheet.py`; compute as a separate derived layer on top of extracted data | Keeps "what the document says" separate from "our opinion of applicant risk" — easier to audit and re-derive |
| 20 | ✅ Done | `CreditUnionInfo.name` | ~~Single LLM pass, sometimes comes back empty; `upsert_bank_info` hard-fails when it does~~ | Implemented all three layers: (1) strengthened primary prompt in `extract_credit_union_info` listing where names hide; (2) `extract_credit_union_name_fallback()` — focused retry fired only when the primary pass returns empty; (3) `_name_from_filename()` last-resort fallback in `ratesheetuploader`, flagged via `name_inferred_from_filename: true` in the API response. Note: `/parse-rate-sheet-markdown` only gets layers 1–2 (no filename available there) | `name` is a required identifier downstream (DB conflict key), so an empty extraction isn't just a data-quality gap — it hard-blocks saving that rate sheet at all |
| 21 | ⬜ Not started | `CreditUnionInfo.contact_person` | Single flattened `str` — prompt explicitly says to "combine all buyer/funder/staff contact names + titles + phones" into one field | Structure into `List[ContactPerson]` with `name`, `title/role`, `phone`, `email` per person | Squashing multiple distinct contacts (dealer support vs. funding vs. underwriting) into one string is lossy and can't be queried/filtered by role |
| 22 | ⬜ Not started | `Contact.website` | Unconstrained `str`, no format validation or normalization; only one field, but rate sheets often reference multiple URLs (general site vs. dealer/funding portal, which usually appears in `ParticipationAndFunding.funding` instead) | Validate/normalize as a URL (consistent scheme, no trailing slash); keep `website` for the general site and route portal/application URLs into `FundingInfo` where they conceptually belong instead of overloading `Contact.website` | An LLM can currently return non-URL junk ("N/A", plain text) and it passes through silently; a portal URL landing in the wrong field is also just wrong data |
| 23 | ⬜ Not started | `Contact.email` | Unconstrained `str` | Validate as a proper email format at extraction/parse time | Same silent-garbage risk as website; email is also useful for entity resolution (see #25) |
| 24 | ⬜ Not started | `CreditUnionInfo.address` | Single free-text blob, no city/state/zip breakdown | Structure into `address_city` / `address_state` / `address_zip` (keep raw `address` too) | Can't currently be cross-checked against `out_region_list` or used for state-licensing eligibility (relates to #16) — a structured address is a prerequisite for that |
| 25 | ⬜ Not started | Institution identity / de-dup | `name` is the sole upsert key (`ON CONFLICT (name)` in `credit_union_mutations.py`); no secondary identity signal exists | Extract a normalized `website_domain` (from website/email) and, if present in the document, `ncua_charter_number` / `routing_number`, to use as a secondary identity/de-dup key | Free-text name wording can vary between two uploads of the same institution ("ABC FCU" vs "ABC Federal Credit Union"), silently creating duplicate `bank_info` rows instead of updating the existing one — directly compounds #20 |
| 26 | ⬜ Not started | `Contact.phone` / `fax` | Free text, inconsistent formats across documents (`"(555) 123-4567"` vs `"555.123.4567"`) | Normalize to a consistent format (e.g. E.164) at extraction time | Lower priority — mainly matters if these numbers ever feed automated outreach/dialing tools |
| 27 | ✅ Done | Vehicle eligibility in matching | ~~`vehicle_type`, `min_model_year`, `max_model_year`, `mileage_limit` were extracted and stored per term row, but `_find_best_rate` only filtered on `credit_score` and `loan_amount` — vehicle year/type/mileage were never checked~~ | `find_best_bank`/`_find_best_rate` gained `vehicle_type`, `vehicle_model_year`, `vehicle_mileage` params (all optional, no-op when omitted). Query now filters `vehicle_type = :vehicle_type`, `min_model_year <= :vehicle_model_year <= max_model_year`, `mileage_limit_value >= :vehicle_mileage` — each as `(param IS NULL OR column IS NULL OR ...)` so an unset applicant input or an unset program bound never wrongly excludes anything. Also switched the SELECT/return-row wiring from positional column indices to named `row._mapping` access, since adding 4 new SELECT columns would otherwise have silently shifted every downstream index. **Not yet populated by any caller** — `findback.py` has no vehicle year/type input today (same gap as #28's `applicant_conditions`) | Data was captured but silently unused — a program's rate could be returned for a vehicle that program doesn't actually cover (e.g. a used-car tier's rate offered for a brand-new car) |
| 28 | ✅ Done | Discounts/rate adjustments in matching | ~~`rate_policy_items` extracted per bank, but `_find_best_rate` only queried `loan_program_items` — discounts were never joined or netted against the tier rate~~ | Added `AvailableDiscount.condition_type: Literal["autopay","estatements","existing_member","hybrid_ev","checking_account","first_responder_healthcare","other"]` (dropped `payroll_deduction` — not clearly tied to a rate in the sample data) and `AvailableRateAdjustment.condition_type: Literal["ltv_threshold","mileage_surcharge","other"]` + `threshold_value: float` (derived from `conditions`/`description`). Wired into `bank_finder._find_best_rate` via new `_compute_rate_delta()`: discounts always reduce the rate, `ltv_threshold` reduces when `ltv_ratio <= threshold_value`, `mileage_surcharge` **increases** when `vehicle_mileage >= threshold_value` (evidence-grounded — these behave oppositely in the source documents). `find_best_bank` gained `applicant_conditions`/`ltv_ratio`/`vehicle_mileage` params (all optional, no-op when omitted — zero behavior change for existing callers). `findback.py` now computes and passes real `ltv_ratio` (loan_amount/vehicle_price, both already available there); `applicant_conditions`/`vehicle_mileage` are wired but **not yet populated by any caller** — the frontend doesn't collect autopay/existing-member/vehicle-mileage data yet | The "best rate" returned today was just the tier's raw list rate — not the true best rate a qualifying applicant could actually get, which undermined the core "find best bank" goal |
| 29 | ✅ Done | Term length as a matching input | ~~`find_best_bank` had no `desired_term_in_months` parameter; `_find_best_rate` returned whichever single term row had the lowest rate regardless of length~~ | Added `desired_term_in_months` param (optional, no-op when omitted) — filters to `term_in_months = :desired_term_in_months` exactly. Implemented against the existing single `term_in_months` column (exact match), **not** a min/max range — #12 (splitting ranges like "61–72mo" into `term_min_in_months`/`term_max_in_months`) hasn't been implemented yet, so there's no range to match against. **Not yet populated by any caller** — same gap as #27/#28 | A 36-month rate could previously be returned to an applicant who wants a 72-month loan — those aren't comparable offers |
| 30 | ✅ Done | Membership eligibility structure | ~~`membership_eligibility` is free text; `is_credit_union_member_required` only flags that membership is required, not whether *this* applicant can actually join~~ | Added `CreditUnionInfo.membership_paths: List[Literal["geographic_common_bond","employer_affinity","family_of_member","association_partner_opt_in","open_to_all","other"]]` alongside the free text, wired through `bank_info.membership_paths` (mutations/retrieval/migration). Wired into matching via `find_best_bank`'s new `applicant_membership_paths` param (optional, no-op when omitted) and `_bank_membership_eligible()`: a bank passes if it has no `membership_paths` on file (unknown ≠ excluded), offers `"open_to_all"`, or shares at least one path with the applicant's claim. **Not yet populated by any caller** — `findback.py` doesn't pass this, since there's no frontend input for "which membership path are you claiming" yet; geographic eligibility is unaffected (still handled separately via `out_region_list`) | A user can pass the geographic filter (`out_region_list`) but still be structurally ineligible to join — matching should pre-filter these out, not just rank them |
| 31 | ⬜ Not started | Rate-sheet staleness / versioning | Confirmed in `credit_union_mutations.py`: `bank_info` upserts via `ON CONFLICT (name) DO UPDATE`, so each new upload fully overwrites the prior snapshot — `updated_at` exists but there's no retained history, no staleness signal surfaced to the matching result, and no `is_active` flag | (a) Surface `updated_at`/`effective_date` age in the best-bank response so a stale offer isn't presented as current without caveat; (b) add an `is_active` flag so a bank can be pulled out of rotation without deleting its record | Serving a rate that's months out of date as if it were current is a real risk in a tool whose whole purpose is finding the best current offer |
| 32 | ⬜ Not started — **needs scope decision, not yet designed** | Loan purpose (purchase vs. refinance) | Not captured anywhere in the schema. Evidence it exists in real sheets: CHRISTIAN COMMUNNITY CU's program table is literally labeled "New/Used/Refi" per tier (e.g. `"A+" PAPER New/Used/Refi`), meaning refinance has its own pricing distinct from a new purchase at the same tier — currently that distinction would be silently lost or misfiled during extraction | Not proposing a concrete field yet — could be a simple `is_refinance: bool` on `LoanProgram`, or a broader `loan_purpose: Literal["purchase","refinance","private_party","lease_buyout"]` if other sheets show more variety. Needs your input on whether refinance pricing matters for the matching use case before designing this | If refinance rates differ from purchase rates at a bank and this isn't captured, a refinance applicant could be shown a purchase-only rate as their "best offer" |

## Suggested Implementation Order

1. **✅ Correctness fixes first — DONE 2026-08-02** (no new fields, low risk):
   - #18 — fix stale `current_year` default
   - #20 — ensure `credit_union_info.name` is always extracted
   - #1, #2, #3, #4 — numeric type conversions for rate/DTI/LTV/mileage
2. **✅ Standardization — DONE 2026-08-03** (enums/constants):
   - #6, #7, #8, #9, #10
3. **New fields** (schema additions, requires new DB columns + prompt sections):
   - #11, #12, #13, #14, #15, #16, #21, #24
4. **Infrastructure / process**:
   - #5 — validation constraints (can be layered in alongside any of the above)
   - #17 — audit metadata
   - #19 — architectural guardrail for future credibility-scoring work (no schema change, just a design note)
   - #22, #23, #26 — contact field validation/normalization (website, email, phone/fax)
5. **Data integrity**:
   - #25 — secondary identity key (`website_domain`, charter/routing number) to prevent duplicate `bank_info` rows on re-upload; should land alongside or shortly after #20 since both touch the same upsert-key problem
6. **Matching algorithm (`bank_finder.py`)** — highest business value, since this data is already extracted/stored and simply not used:
   - **✅ #27 — DONE 2026-08-03** — enforce vehicle year/type/mileage eligibility in `_find_best_rate`
   - **✅ #28 — DONE 2026-08-03** — apply discounts/rate adjustments before ranking
   - **✅ #29 — DONE 2026-08-03** — add term length as a matching input
   - **✅ #30 — DONE 2026-08-03** — pre-filter by membership eligibility, not just geography
   - #31 — surface data staleness / add `is_active` flag

## Implementation Log

### Phase 1 — Correctness fixes (#1, #2, #3, #4, #18, #20) — done 2026-08-02

**Design decision:** for #1–#4, rather than asking the LLM to *also* emit a numeric field (extra
prompt complexity, another chance to disagree with the raw string), the numeric `*_value` fields
are derived deterministically from the existing raw string fields via a Pydantic `model_validator`
in `app/models/rate_sheet.py`. This guarantees `rate_value` and `rate` (etc.) can never disagree,
adds no LLM cost, and is fully additive — existing string fields are untouched, so nothing that
reads them today breaks.

**Files changed:**

| File | Change |
|---|---|
| `app/models/rate_sheet.py` | Added `_extract_percentage()` / `_extract_int()` helpers; added `rate_value` (`TermOption`), `maximum_debt_to_income_ratio_value` (`CreditUnionInfo`), `base_ltv_value`/`max_ltv_value` (`LTVDetails`), `mileage_limit_value` (`LoanProgram`), each derived via `@model_validator(mode="after")` |
| `app/services/rate_sheet_parser.py` | #18: `current_year` defaults changed from hardcoded `2025` to `Optional[int] = None`, resolved via `date.today().year` at call time in `parse_rate_sheet_from_markdown`, `extract_all_loan_programs`, `extract_single_loan_program`. #20: strengthened `extract_credit_union_info`'s prompt (name-location checklist); added `extract_credit_union_name_fallback()` (narrow focused retry) wired into `parse_rate_sheet_from_markdown` |
| `app/api/routers/rate_sheets.py` | #20: added `_name_from_filename()` last-resort fallback, wired into `/ratesheetuploader`, flagged via `name_inferred_from_filename: true` in the response. #18: `/parse-rate-sheet-markdown`'s stale `2026` default replaced with `date.today().year` |
| `scripts/run_migrations.py` | Added 5 additive `ALTER TABLE ... ADD COLUMN IF NOT EXISTS` statements for `bank_info.maximum_debt_to_income_ratio_value`, `loan_program_items.{base_ltv_value,max_ltv_value,mileage_limit_value,rate_value}` |
| `app/services/credit_union_mutations.py` | `upsert_bank_info`, `upsert_program`, `upsert_tier`, `upsert_term` all updated to read/write the new `*_value` columns alongside the existing raw-text ones |
| `app/services/credit_union_retrieval.py` | `get_bank_info` and `get_loan_programs` updated to return the new `*_value` fields in API responses |
| `app/services/bank_finder.py` | DTI filter now prefers `maximum_debt_to_income_ratio_value` (via new `_bank_max_dti()` helper), falling back to text-parsing only for rows not yet re-ingested. `_find_best_rate` now sorts on `COALESCE(rate_value, <numeric cast of rate text>)` instead of `ORDER BY rate ASC` on the raw TEXT column |

**Bug found and fixed along the way (not originally in the doc):** `_find_best_rate`'s old
`ORDER BY rate ASC` sorted the `rate` **TEXT** column lexicographically, not numerically — e.g.
`"10.50%"` sorts before `"9.99%"` as text. This meant the "lowest rate" picked within a bank could
already be wrong whenever rates crossed a digit-count boundary. Fixed as part of wiring in
`rate_value`.

**Backward compatibility:** all `*_value` columns are nullable and additive. Rows ingested before
this change have `NULL` in the new columns until that bank's rate sheet is re-uploaded through the
parser; `bank_finder.py` and the mutation/retrieval layers all fall back to the original text-based
behavior for those rows, so nothing regresses for existing data — it just doesn't get the fix until
re-ingested (see open question below on backfill).

**Verification performed:**
- `pytest tests/ --ignore=tests/integration` → 49 passed
- `pytest tests/integration/test_bank_finder.py tests/integration/test_bank_finder_executable.py` → 8 passed (against local dev DB; these use mock data with `rate_value`/`*_value` left `NULL`, so they exercise the legacy-row fallback paths)
- Ran `scripts/run_migrations.py` against the local dev DB (`PGHOST=localhost`) — additive, idempotent, succeeded
- Manual round-trip script: built a `CreditUnionRateSheet` from fake extracted data → confirmed `rate_value=5.25`, `maximum_debt_to_income_ratio_value=45.0`, `mileage_limit_value=125000`, `base_ltv_value=100.0`/`max_ltv_value=125.0` all derived correctly → ran through `upsert_bank_info`/`upsert_loan_program_items` → read back via `get_bank_info`/`get_loan_programs` → all values round-tripped correctly → cleaned up test row

**Not done as part of Phase 1:**
- No backfill of existing DB rows — new columns are `NULL` for previously-ingested banks until re-upload (see Open Questions)
- Migration was only run against the local dev DB — needs to run in other environments before those `bank_finder` improvements take effect there (this happens automatically via the Kubernetes init container per `scripts/run_migrations.py`'s docstring, on next deploy)
- Phases 2–6 (#5–#17, #19, #21–#31) — not started

### Phase 2 — Standardization (#6, #7, #8, #9, #10) — done 2026-08-03

**Enum values** were not guessed — derived by grepping all 21 sample rate sheets in `upload_pdf/*.md`
for real occurrences of credit-bureau names, fee terminology, and vehicle-type language, then
confirmed with the user on three genuine design forks: auto-only scope for `vehicle_type` (#8),
`condition_type` split into separate discount/adjustment enums (relevant to #28, decided now since
it's the same modeling question), and `membership_paths` as a list not a single value (relevant to
#30). Full citations are in the table above for #6, #8, #10.

**Design decision:** unlike Phase 1's numeric fields (regex-derivable from a raw string with zero
ambiguity), these are semantic classification tasks — mapping "Auto FICO V2" → `FICO_Auto_2` or
"Dealer Reserves: 1.50%..." → `dealer_flat` needs judgment a regex can't reliably do. So these fields
are LLM-classified via `Literal` types passed through LangChain's `with_structured_output`
(function-calling), which forces the model to pick one of the allowed values rather than emit free
text — enforcement happens at the schema level, not just via prompt wording. The one exception is
`tier_rank` (#9), which *is* fully derivable without the LLM (it's just "sort tiers by
`min_credit_score` descending") — computed by a `LoanProgram` model_validator, same
deterministic-over-LLM preference as Phase 1.

**A pre-existing gap found while implementing #6:** `Guidelines` data (income_requirements,
vehicle_restrictions, proof_of_income_rules, underwriting_rules, documentation_required) is extracted
by `extract_guidelines()` but **was never persisted at all** — `credit_union_mutations.upsert_bank_info`
pulled a `guidelines` dict but never referenced it again (dead code, confirmed by grep). This predates
Phase 2. I wired persistence for the two *new* fields this phase introduces (`credit_bureau`,
`credit_score_model` → `bank_info.credit_bureau`/`credit_score_model`) since leaving newly-added
fields unsaved would defeat the point, but did **not** fix persistence for the rest of `Guidelines` —
that's a larger, separate gap. Candidate for a new doc item if you want it addressed.

**Files changed:**

| File | Change |
|---|---|
| `app/models/rate_sheet.py` | Added `ValueType`, `FeeCategory`, `CreditBureau`, `CreditScoreModel`, `VehicleType` `Literal` type aliases. `Fee.value_type`/`AvailableDiscount.value_type`/`AvailableRateAdjustment.value_type` changed to `Optional[ValueType]`. `Fee.fee_category` added. `LoanProgram.vehicle_type` changed to `Optional[VehicleType]`. `Guidelines.credit_bureau`/`credit_score_model` added (raw `credit_bureau_used` kept). `LoanTier.tier_rank` added; `LoanProgram._derive_tier_ranks()` model_validator computes it by sorting `loan_tiers` by `min_credit_score` descending, unscored tiers pushed to the end in original order |
| `app/services/rate_sheet_parser.py` | `extract_guidelines` prompt: added the full `credit_bureau`/`credit_score_model` taxonomy with examples. `extract_rate_policy` prompt: added `fee_category` taxonomy. `extract_single_loan_program` prompt: `vehicle_type` now says "New"/"Used"/"Certified Pre-Owned" only, explicitly told to leave null for non-auto programs |
| `scripts/run_migrations.py` | Added 4 additive columns: `bank_info.credit_bureau`, `bank_info.credit_score_model`, `rate_policy_items.fee_category`, `loan_program_items.tier_rank` (all `TEXT`/`INTEGER`, no DB-level CHECK constraint — enforcement is at the Pydantic/LLM layer, matching how `item_type`/`value_type` were already handled) |
| `app/services/credit_union_mutations.py` | `upsert_bank_info` now reads `guidelines.get("credit_bureau")`/`credit_score_model` (first real use of that previously-dead `guidelines` variable). `upsert_rate_policy_items`'s shared query gained `fee_category` (`None` for discount/adjustment rows, classified value for fee rows). `upsert_tier`/`upsert_term` gained `tier_rank` |
| `app/services/credit_union_retrieval.py` | `get_bank_info`'s `guidelines` dict now returns `credit_bureau`/`credit_score_model` (previously always `None`). `get_rate_policy` returns `fee_category` on fee items. `get_loan_programs` returns `tier_rank` per tier |

**Backward compatibility:** same posture as Phase 1 — all new columns nullable and additive, no
Pydantic-level backfill needed since `/update` (`credit_unions.py`) and the retrieval layer both work
with raw dicts, not re-validated Pydantic models, so old free-text values already in the DB are
unaffected and still readable.

**Verification performed:**
- `pytest tests/ --ignore=tests/integration` → 49 passed
- `pytest tests/integration/test_bank_finder.py tests/integration/test_bank_finder_executable.py` → 8 passed
- Model-level smoke test: `tier_rank` derivation (A+/A/B/unscored → ranks 1/2/3/4 correctly), `Literal` correctly rejects out-of-scope `vehicle_type` (e.g. "Motorcycle" raises `ValidationError`), `fee_category`/`value_type` round-trip
- Ran `scripts/run_migrations.py` against the local dev DB — additive, idempotent, succeeded
- Manual round-trip script: built a `CreditUnionRateSheet` with discounts/fees/tiers/guidelines → confirmed `tier_rank`, `credit_bureau`/`credit_score_model`, `fee_category`, `vehicle_type` all derived correctly → ran through `upsert_bank_info`/`upsert_rate_policy_items`/`upsert_loan_program_items` → read back via `get_bank_info`/`get_rate_policy`/`get_loan_programs` → all values round-tripped correctly → cleaned up test row

**Not done as part of Phase 2:**
- `Guidelines`' other fields (income_requirements, vehicle_restrictions, proof_of_income_rules,
  underwriting_rules, documentation_required) still aren't persisted — pre-existing gap, not
  introduced here, not fixed here
- No backfill of existing DB rows into the new categories — new columns are `NULL` for
  previously-ingested banks until re-upload
- Phases 3–6 (#5, #11–#31 except the enum decisions already made for #28/#30) — not started

### Phase 6 (partial) — Matching algorithm: #28, #30 — done 2026-08-03 (see below for #27, #29)

Implemented #28 and #30 out of order (ahead of #27/#29/#31, and ahead of Phases 3–5) at the user's
request, since the enum values for both were already confirmed during Phase 2's research pass.

**Design decisions:**
- **Discounts vs. adjustments have opposite signs, evidence-grounded, not assumed:** discounts
  (`AvailableDiscount`) always reduce the rate. Adjustments (`AvailableRateAdjustment`) can go either
  way depending on `condition_type` — `ltv_threshold` reduces the rate (CoastHills: "80% LTV or
  less = 0.25%" off), `mileage_surcharge` **increases** it (COASTHLLS: "Over 100k Miles add 1% to
  rate"). `_compute_rate_delta()` in `bank_finder.py` applies the sign per `condition_type`
  explicitly rather than treating all adjustments uniformly.
- **`threshold_value` added to `AvailableRateAdjustment`** (not originally in the doc's #28
  proposal) — realized while designing the matching logic that "if applicant's LTV ≤ 80%, apply
  -0.25%" can't be evaluated without a structured numeric threshold; the original plan only had
  `condition_type`, which classifies *what kind* of adjustment it is but not *at what number* it
  fires. Derived automatically (same deterministic-over-LLM pattern as Phase 1) from
  `conditions`/`description` based on `condition_type`.
- **Bank-wide discounts, not tier/term-specific:** `rate_policy_items` has no `tier_name`/
  `term_in_months` linkage, so a bank's discount/adjustment delta is a uniform offset applied to
  whichever tier/term row was already selected as that bank's cheapest base rate — computing the
  delta after picking the base row (rather than before) is mathematically equivalent and simpler.
- **Only `percentage`-type items are applied to the rate** — a `fixed_amount` value doesn't have a
  well-defined effect on a percentage interest rate (it more plausibly reduces a fee); such rows are
  skipped in `_compute_rate_delta()` rather than guessed at.
- **Zero-overhead when unused:** `find_best_bank`'s new params (`applicant_membership_paths`,
  `applicant_conditions`, `ltv_ratio`, `vehicle_mileage`) are all optional and no-op when omitted —
  same pattern as the existing `dti_ratio` param. `_find_best_rate` skips the extra per-bank
  `rate_policy_items` query entirely (`apply_discounts` flag) when none of the discount-related
  params are supplied, so existing callers see zero behavior change and zero extra DB round trips.

**Applicant-data reality check (checked `findback.py` before wiring):** only `ltv_ratio` is
computable from data the `/findback` endpoint already collects (`loan_amount` / `vehicle_price`,
both already resolved there) — wired end-to-end. `applicant_conditions` (autopay/existing-member/
etc.) and `vehicle_mileage` and `applicant_membership_paths` have no corresponding frontend input
today, so `bank_finder.py` accepts and correctly handles them, but `findback.py` doesn't pass real
values for them yet. This is a genuine gap, not silently pretended-away — flagged here and in the
table above.

**Files changed:**

| File | Change |
|---|---|
| `app/models/rate_sheet.py` | Added `DiscountConditionType`, `AdjustmentConditionType`, `MembershipPath` `Literal` aliases. `AvailableDiscount.condition_type` added. `AvailableRateAdjustment.condition_type`/`threshold_value` added (`threshold_value` derived via new `model_validator`). `CreditUnionInfo.membership_paths` added |
| `app/services/rate_sheet_parser.py` | `extract_rate_policy` prompt: added `condition_type` taxonomy for both discounts and adjustments. `extract_credit_union_info` prompt: added `membership_paths` taxonomy (multi-path, explicitly told to list every path that applies) |
| `scripts/run_migrations.py` | Added `rate_policy_items.condition_type`, `rate_policy_items.threshold_value`, `bank_info.membership_paths` (TEXT[], matching `out_region_list`'s existing array pattern) |
| `app/services/credit_union_mutations.py` | `upsert_bank_info` writes `membership_paths`. `upsert_rate_policy_items`'s shared query gained `condition_type`/`threshold_value` (both `None` for fee rows) |
| `app/services/credit_union_retrieval.py` | `get_bank_info` returns `membership_paths`. `get_rate_policy` returns `condition_type` on discount/adjustment items and `threshold_value` on adjustment items |
| `app/services/bank_finder.py` | New `_bank_membership_eligible()` helper + Step 2c filter in `find_best_bank`. New `_compute_rate_delta()` + `apply_discounts` short-circuit in `_find_best_rate`. Return dict gained `rate_value` (base), `effective_rate` (net of discounts), `applied_conditions` (list of what was applied) |
| `app/api/routers/findback.py` | Computes `ltv_ratio = loan_amount / vehicle_price * 100` and passes it through to `find_best_bank` |

**Verification performed:**
- `pytest tests/ --ignore=tests/integration` → 49 passed; `pytest tests/integration/test_bank_finder.py test_bank_finder_executable.py` → 8 passed (all pre-existing tests pass unchanged, confirming the new optional params don't alter default behavior)
- Ran `scripts/run_migrations.py` against the local dev DB — additive, idempotent, succeeded
- Isolated verification against `_find_best_rate`/`_bank_membership_eligible` directly (not the full `find_best_bank` pipeline, to avoid interference from other real bank data already in the shared dev DB): confirmed autopay discount (-0.25%), stacked autopay+LTV discount (-0.75% total), LTV adjustment correctly *not* applied above its threshold, mileage surcharge correctly *adds* to the rate (+1.00%, opposite sign from discounts), and membership eligibility logic (open_to_all always passes, matching path passes, non-matching path excluded, unknown bank data doesn't exclude) — all correct

**Not done as part of this pass:**
- #27 (vehicle year/type/mileage eligibility) and #29 (term length as a matching input) — done in a
  follow-up pass immediately after, see below
- #31 (staleness/`is_active`) — not implemented
- No frontend/product work to actually collect `applicant_conditions`/`vehicle_mileage`/
  `applicant_membership_paths` from a real applicant — the backend is ready, nothing calls it with
  real values yet
- Phases 3–5 (#5, #11–#17, #19, #21–#26) — not started

### Phase 6 (continued) — Matching algorithm: #27, #29 — done 2026-08-03

**Design decisions:**
- **`vehicle_mileage` reused, not duplicated:** #27 needs mileage for a hard eligibility gate
  (exclude programs the vehicle's mileage exceeds), while #28 already used `vehicle_mileage` for a
  soft rate surcharge. Same parameter serves both, applied at two different points — a program-level
  `WHERE` filter for eligibility, `_compute_rate_delta()` for pricing — rather than adding a second,
  confusingly-similarly-named parameter.
- **`(param IS NULL OR column IS NULL OR ...)` filter pattern**, same as the DTI/membership filters
  in #28/#30: an omitted applicant input never filters anything, and an unset program-level bound
  (e.g. a program without a stated `vehicle_type`) never wrongly excludes a row just because the
  data wasn't extracted — "unknown" is treated as "don't exclude," not "fails the check."
- **Term length is exact-match, not range-match.** The doc's original #29 proposal said "once term
  ranges are extraction-complete (relates to #12)" — #12 (`term_min_in_months`/`term_max_in_months`)
  hasn't been implemented, so there's no min/max range to match a desired term against yet. Filtering
  on the existing single `term_in_months` column via exact equality is what's actually achievable
  today; revisit once #12 lands.
- **Bug found and fixed while adding 4 new SELECT columns:** the query and result-row unpacking in
  `_find_best_rate` used positional list indices (`row[0]`, `row[5]`, etc.). Adding `vehicle_type`,
  `min_model_year`, `max_model_year`, `mileage_limit_value` to the SELECT would have silently shifted
  every downstream index (caught before it shipped, while writing this change — not caught by tests,
  since the existing tests don't assert on `interest_rate`/`rate_value` values that would reveal a
  shift). Switched the whole row-unpacking block to named `row._mapping["column_name"]` access,
  eliminating this entire class of bug going forward.
- **`asyncpg.exceptions.AmbiguousParameterError` on the new filter params:** binding a bare `None`
  into a `:param IS NULL OR ...` comparison with no other type context fails under `asyncpg`
  (unlike `psycopg2`) — it can't infer the parameter's SQL type. Fixed with explicit `CAST(:param AS
  TEXT)` / `CAST(:param AS INTEGER)` on each of the four new filter parameters. Caught by running the
  integration test suite, not by unit-level model tests — a reminder that this class of DB-driver
  quirk only surfaces against a real Postgres connection.

**Files changed:**

| File | Change |
|---|---|
| `app/services/bank_finder.py` | `find_best_bank`/`_find_best_rate` gained `vehicle_type`, `vehicle_model_year`, `desired_term_in_months` params (all optional, no-op when omitted). Main query gained 4 new filter clauses + 4 new SELECT columns. Row-unpacking switched from positional indices to `row._mapping` |

**No migration needed** — `vehicle_type`, `min_model_year`, `max_model_year`, `mileage_limit_value`,
`term_in_months` all already existed on `loan_program_items` from earlier phases.

**Applicant-data reality check:** same conclusion as #28/#30 — `findback.py` has no vehicle
year/type or desired-term input from the applicant today, so these params are wired and tested in
`bank_finder.py` but not yet populated by any real caller.

**Verification performed:**
- `pytest tests/ --ignore=tests/integration` → 49 passed; integration bank-finder tests → 8 passed
  (unchanged — confirms zero behavior change for existing callers)
- Isolated verification directly against `_find_best_rate` with two competing programs at one bank
  (a cheaper "Used"/72-month/mileage-capped program vs. a pricier "New"/60-month/uncapped one):
  confirmed the cheaper program wins with no filters; `vehicle_type="New"` correctly excludes the
  cheaper Used program; `vehicle_model_year` correctly matches only the program whose range covers
  it and returns no offer when neither range covers it; `vehicle_mileage` above a program's
  `mileage_limit_value` correctly excludes it; `desired_term_in_months` correctly picks the exact
  length even when a different length is cheaper, and returns no offer when no term matches exactly
- Caught and fixed an `asyncpg.exceptions.AmbiguousParameterError` during this verification (see
  design decisions above) — first attempt failed, root-caused via the integration test traceback,
  fixed with explicit `CAST(...)`, re-verified clean
- Confirmed no stray test rows were left behind in the shared dev DB afterward (also found and
  cleaned up one stray row left over from the earlier #28/#30 verification pass)

**Not done as part of this pass:**
- #31 (staleness/`is_active`) — not implemented
- No frontend/product work to collect vehicle year/type or desired term from a real applicant
- Phases 3–5 (#5, #11–#17, #19, #21–#26) — not started

## Open Questions Before Implementation

- Do we need to re-parse already-ingested rate sheets once the schema changes, or only apply going forward? (Now concretely relevant for Phase 1: existing `bank_info`/`loan_program_items` rows have `NULL` in the new `*_value` columns until re-uploaded.)
- Should `rate_value`/`apr` etc. be `Decimal` or `float` given how they're compared in SQL (`rate_policy_items`, `loan_program_items` currently store `rate` as string)? (Phase 1 used `float` in the Pydantic models; DB columns are `NUMERIC`.)
- What's the source of truth for `credit_score_model` when a rate sheet doesn't state it explicitly — default to `"Unspecified"` or infer from bureau name patterns?
