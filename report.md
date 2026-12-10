# Simulated allocation replay report

> **Simulated allocations are modelled allocations, not fills. Reference-price-valued proceeds are a pricing convention, not observed execution. This is not a fill prediction, a proceeds guarantee, or a manipulation finding.**

| Report item | Value |
|---|---|
| policies rendered | EW, HC, AT, RV |
| dataset id | ds:698676b0f7507f3d9f0d95af959c8167c8fdcbe2de08221da767236b4e298b6a |
| provider / underlying source | liquidity_research_synthetic / not supplied |
| adapter | synthetic:demo 1.0 |
| engine version | 0.2.0.dev0+phase2 |
| calendar | ngx-like 1.0-ph2-placeholder |
| adjustment basis | unadjusted |
| licensing mode | demonstration_permitted |
| rows in dataset | 52 |
| snapshots | snap:be63afbe634f009a5a3fb61ad3d14e974063c337aa3d63e611d774d93f072dcd |
| derived from | none |

## 1. Results at a glance

Every figure below is a *simulated allocation* valued at a reference price; it is not a record of fills.

| Policy | Ex-post scenario | Complete | Allocated shares | Residual shares | Residual as share of order | Completion session | Reference-price-valued proceeds (kobo) | Arrival-benchmark proceeds (kobo) | Slippage (kobo) | Residual notional (kobo) | Blocked sessions |
|---|---|---|---|---|---|---|---|---|---|---|---|
| EW | no | **no — incomplete** | 7,733,334 | 266,666 | 3% | n/a | 9,919,200,174 | 9,280,000,800 | 639,199,374 | 335,999,160 | 1 |
| HC | no | **no — incomplete** | 7,169,225 | 830,775 | 10% | n/a | 9,217,984,670 | 8,603,070,000 | 614,914,670 | 1,046,776,500 | 5 |
| AT | no | **no — incomplete** | 4,072,139 | 3,927,861 | 49% | n/a | 5,094,193,676 | 4,886,566,800 | 207,626,876 | 4,949,104,860 | 6 |
| RV | yes — ex-post scenario | **no — incomplete** | 4,574,651 | 3,425,349 | 43% | n/a | 5,814,652,267 | 5,489,581,200 | 325,071,067 | 4,315,939,740 | 5 |

Residual shares and residual notional are shown for every policy, including the ones that completed, so an incomplete order is never read as a filled one.

## EW

Policy version 1.0; scenario tag `observed`.

**Assumptions for this section**

| Assumption | Value |
|---|---|
| order shares | 8,000,000 |
| horizon sessions | 40 |
| first replay session | 2025-12-24 |
| scenario tag | observed |
| dataset id | ds:698676b0f7507f3d9f0d95af959c8167c8fdcbe2de08221da767236b4e298b6a |
| request id | req:630cceff3fe96dc29d9af4f0ed8d6e061d02c676f6ee84e1b5fbb05d51f9a695 |
| calendar version | 1.0-ph2-placeholder |
| arrival basis | ArrivalBasis.LAST_PRE_START_SESSION |
| arrival session | 2025-12-23 |
| arrival price | 1,200 kobo (NGN 12.00) |

**Policy parameters**

| Parameter | Value |
|---|---|
| policy id | EW |
| participation cap alpha | 1/10 |
| capacity multiplier kappa | 1/10 |
| trailing window W | 5 |
| minimum prior sessions m | 1 |
| equal-share sessions S | 30 |
| hard block on breach | no |
| policy version | 1.0 |

**Completion and residual**

- order shares: 8,000,000
- allocated shares across the replay: 7,733,334
- residual shares after the replay: 266,666 (3% of the order)
- status: **incomplete**
- the residual position is displayed alongside every figure in this section; the order is not complete.

**Per-session simulated allocation**

| t | Session date | Volume shares | Reference price | Simulated allocation q_t (shares) | Remaining after | Participation q_t/V_t | Block code | Advisories | Quality flags |
|---|---|---|---|---|---|---|---|---|---|
| 1 | 2025-12-24 | 2,390,368 | 1,200 | 266,667 | 7,733,333 | 266667/2390368 | - | participation_breach | ok |
| 2 | 2025-12-25 | 2,916,067 | 1,204 | 266,667 | 7,466,666 | 266667/2916067 | - | - | ok |
| 3 | 2025-12-26 | 2,522,643 | 1,207 | 266,667 | 7,199,999 | 88889/840881 | - | participation_breach | ok |
| 4 | 2025-12-29 | 2,779,689 | 1,211 | 266,667 | 6,933,332 | 88889/926563 | - | - | ok |
| 5 | 2025-12-30 | 1,974,691 | 1,214 | 266,667 | 6,666,665 | 266667/1974691 | - | participation_breach | ok |
| 6 | 2025-12-31 | 2,193,305 | 1,218 | 266,667 | 6,399,998 | 266667/2193305 | - | participation_breach | ok |
| 7 | 2026-01-01 | 1,725,321 | 1,222 | 266,667 | 6,133,331 | 88889/575107 | - | participation_breach | ok |
| 8 | 2026-01-02 | 1,664,029 | 1,225 | 266,667 | 5,866,664 | 266667/1664029 | - | participation_breach | ok |
| 9 | 2026-01-05 | 2,870,416 | 1,229 | 266,667 | 5,599,997 | 266667/2870416 | - | - | ok |
| 10 | 2026-01-06 | 1,481,205 | 1,233 | 266,667 | 5,333,330 | 88889/493735 | - | participation_breach | ok |
| 11 | 2026-01-07 | 1,582,980 | 1,242 | 266,667 | 5,066,663 | 88889/527660 | - | participation_breach | ok |
| 12 | 2026-01-08 | 1,455,029 | 1,250 | 266,667 | 4,799,996 | 266667/1455029 | - | participation_breach | ok |
| 13 | 2026-01-09 | 1,217,132 | 1,259 | 266,667 | 4,533,329 | 266667/1217132 | - | participation_breach | ok |
| 14 | 2026-01-12 | 1,071,526 | 1,268 | 266,667 | 4,266,662 | 266667/1071526 | - | participation_breach | ok |
| 15 | 2026-01-13 | 1,083,833 | 1,277 | 266,667 | 3,999,995 | 266667/1083833 | - | participation_breach | ok |
| 16 | 2026-01-14 | 863,705 | 1,285 | 266,667 | 3,733,328 | 266667/863705 | - | participation_breach | ok |
| 17 | 2026-01-15 | 464,922 | 1,294 | 266,667 | 3,466,661 | 88889/154974 | - | participation_breach | ok |
| 18 | 2026-01-16 | 503,377 | 1,303 | 266,667 | 3,199,994 | 266667/503377 | - | participation_breach | ok |
| 19 | 2026-01-19 | 430,163 | 1,311 | 266,667 | 2,933,327 | 266667/430163 | - | participation_breach | ok |
| 20 | 2026-01-20 | 515,348 | 1,320 | 266,667 | 2,666,660 | 266667/515348 | - | participation_breach | ok |
| 21 | 2026-01-21 | 0 | 1,320 | 266,666 | 2,399,994 | n/a | - | participation_breach | zero_volume, stale_reference_price |
| 22 | 2026-01-22 | 0 | 1,320 | 266,666 | 2,133,328 | n/a | - | participation_breach | zero_volume, stale_reference_price |
| 23 | 2026-01-23 | 0 | 1,320 | 266,666 | 1,866,662 | n/a | - | participation_breach | zero_volume, stale_reference_price |
| 24 | 2026-01-26 | 0 | 1,320 | 266,666 | 1,599,996 | n/a | - | participation_breach | zero_volume, stale_reference_price |
| 25 | 2026-01-27 | 6,000,000 | 1,410 | 266,666 | 1,333,330 | 133333/3000000 | - | - | ok |
| 26 | 2026-01-28 | n/a | n/a | 0 | 1,333,330 | n/a | blocked:missing | - | missing_row |
| 27 | 2026-01-29 | 381,714 | 1,400 | 266,666 | 1,066,664 | 133333/190857 | - | participation_breach | ok |
| 28 | 2026-01-30 | 427,743 | 1,389 | 266,666 | 799,998 | 266666/427743 | - | participation_breach | ok |
| 29 | 2026-02-02 | 282,807 | 1,378 | 266,666 | 533,332 | 266666/282807 | - | participation_breach | ok |
| 30 | 2026-02-03 | 788,846 | 1,368 | 266,666 | 266,666 | 133333/394423 | - | participation_breach | ok |
| 31 | 2026-02-04 | 603,574 | 1,357 | 0 | 266,666 | 0 (no allocation) | - | - | ok |
| 32 | 2026-02-05 | 575,007 | 1,346 | 0 | 266,666 | 0 (no allocation) | - | - | ok |
| 33 | 2026-02-06 | 728,607 | 1,335 | 0 | 266,666 | 0 (no allocation) | - | - | ok |
| 34 | 2026-02-09 | 601,935 | 1,325 | 0 | 266,666 | 0 (no allocation) | - | - | ok |
| 35 | 2026-02-10 | 489,221 | 1,314 | 0 | 266,666 | 0 (no allocation) | - | - | ok |
| 36 | 2026-02-11 | 540,216 | 1,303 | 0 | 266,666 | 0 (no allocation) | - | - | ok |
| 37 | 2026-02-12 | 701,880 | 1,292 | 0 | 266,666 | 0 (no allocation) | - | - | ok |
| 38 | 2026-02-13 | 672,292 | 1,282 | 0 | 266,666 | 0 (no allocation) | - | - | ok |
| 39 | 2026-02-16 | 708,260 | 1,271 | 0 | 266,666 | 0 (no allocation) | - | - | ok |
| 40 | 2026-02-17 | 538,814 | 1,260 | 0 | 266,666 | 0 (no allocation) | - | - | ok |

`n/a` participation means the session supplied no usable volume (missing, zero-volume or suspended): absence of data is never rendered as zero participation.

- sessions with a block code: 1
- sessions with a participation-breach advisory: 25

## HC

Policy version 1.0; scenario tag `observed`.

**Assumptions for this section**

| Assumption | Value |
|---|---|
| order shares | 8,000,000 |
| horizon sessions | 40 |
| first replay session | 2025-12-24 |
| scenario tag | observed |
| dataset id | ds:698676b0f7507f3d9f0d95af959c8167c8fdcbe2de08221da767236b4e298b6a |
| request id | req:f76afee792a726b88e0affe149fdecb8edf7c2de5f527a28295196f5730b2bd9 |
| calendar version | 1.0-ph2-placeholder |
| arrival basis | ArrivalBasis.LAST_PRE_START_SESSION |
| arrival session | 2025-12-23 |
| arrival price | 1,200 kobo (NGN 12.00) |

**Policy parameters**

| Parameter | Value |
|---|---|
| policy id | HC |
| participation cap alpha | 1/10 |
| capacity multiplier kappa | 1/10 |
| trailing window W | 5 |
| minimum prior sessions m | 1 |
| equal-share sessions S | 30 |
| hard block on breach | no |
| policy version | 1.0 |

**Completion and residual**

- order shares: 8,000,000
- allocated shares across the replay: 7,169,225
- residual shares after the replay: 830,775 (10% of the order)
- status: **incomplete**
- the residual position is displayed alongside every figure in this section; the order is not complete.

**Per-session simulated allocation**

| t | Session date | Volume shares | Reference price | Simulated allocation q_t (shares) | Remaining after | Participation q_t/V_t | Block code | Advisories | Quality flags |
|---|---|---|---|---|---|---|---|---|---|
| 1 | 2025-12-24 | 2,390,368 | 1,200 | 204,835 | 7,795,165 | 204835/2390368 | - | - | ok |
| 2 | 2025-12-25 | 2,916,067 | 1,204 | 204,835 | 7,590,330 | 204835/2916067 | - | - | ok |
| 3 | 2025-12-26 | 2,522,643 | 1,207 | 204,835 | 7,385,495 | 204835/2522643 | - | - | ok |
| 4 | 2025-12-29 | 2,779,689 | 1,211 | 204,835 | 7,180,660 | 204835/2779689 | - | - | ok |
| 5 | 2025-12-30 | 1,974,691 | 1,214 | 204,835 | 6,975,825 | 204835/1974691 | - | participation_breach | ok |
| 6 | 2025-12-31 | 2,193,305 | 1,218 | 204,835 | 6,770,990 | 40967/438661 | - | - | ok |
| 7 | 2026-01-01 | 1,725,321 | 1,222 | 204,835 | 6,566,155 | 204835/1725321 | - | participation_breach | ok |
| 8 | 2026-01-02 | 1,664,029 | 1,225 | 204,835 | 6,361,320 | 204835/1664029 | - | participation_breach | ok |
| 9 | 2026-01-05 | 2,870,416 | 1,229 | 204,835 | 6,156,485 | 204835/2870416 | - | - | ok |
| 10 | 2026-01-06 | 1,481,205 | 1,233 | 204,835 | 5,951,650 | 40967/296241 | - | participation_breach | ok |
| 11 | 2026-01-07 | 1,582,980 | 1,242 | 204,835 | 5,746,815 | 40967/316596 | - | participation_breach | ok |
| 12 | 2026-01-08 | 1,455,029 | 1,250 | 204,835 | 5,541,980 | 204835/1455029 | - | participation_breach | ok |
| 13 | 2026-01-09 | 1,217,132 | 1,259 | 204,835 | 5,337,145 | 204835/1217132 | - | participation_breach | ok |
| 14 | 2026-01-12 | 1,071,526 | 1,268 | 204,835 | 5,132,310 | 204835/1071526 | - | participation_breach | ok |
| 15 | 2026-01-13 | 1,083,833 | 1,277 | 204,835 | 4,927,475 | 204835/1083833 | - | participation_breach | ok |
| 16 | 2026-01-14 | 863,705 | 1,285 | 204,835 | 4,722,640 | 40967/172741 | - | participation_breach | ok |
| 17 | 2026-01-15 | 464,922 | 1,294 | 204,835 | 4,517,805 | 204835/464922 | - | participation_breach | ok |
| 18 | 2026-01-16 | 503,377 | 1,303 | 204,835 | 4,312,970 | 204835/503377 | - | participation_breach | ok |
| 19 | 2026-01-19 | 430,163 | 1,311 | 204,835 | 4,108,135 | 204835/430163 | - | participation_breach | ok |
| 20 | 2026-01-20 | 515,348 | 1,320 | 204,835 | 3,903,300 | 204835/515348 | - | participation_breach | ok |
| 21 | 2026-01-21 | 0 | 1,320 | 0 | 3,903,300 | n/a | blocked:no_trade | - | zero_volume, stale_reference_price |
| 22 | 2026-01-22 | 0 | 1,320 | 0 | 3,903,300 | n/a | blocked:no_trade | - | zero_volume, stale_reference_price |
| 23 | 2026-01-23 | 0 | 1,320 | 0 | 3,903,300 | n/a | blocked:no_trade | - | zero_volume, stale_reference_price |
| 24 | 2026-01-26 | 0 | 1,320 | 0 | 3,903,300 | n/a | blocked:no_trade | - | zero_volume, stale_reference_price |
| 25 | 2026-01-27 | 6,000,000 | 1,410 | 204,835 | 3,698,465 | 40967/1200000 | - | - | ok |
| 26 | 2026-01-28 | n/a | n/a | 0 | 3,698,465 | n/a | blocked:missing | - | missing_row |
| 27 | 2026-01-29 | 381,714 | 1,400 | 204,835 | 3,493,630 | 204835/381714 | - | participation_breach | ok |
| 28 | 2026-01-30 | 427,743 | 1,389 | 204,835 | 3,288,795 | 204835/427743 | - | participation_breach | ok |
| 29 | 2026-02-02 | 282,807 | 1,378 | 204,835 | 3,083,960 | 204835/282807 | - | participation_breach | ok |
| 30 | 2026-02-03 | 788,846 | 1,368 | 204,835 | 2,879,125 | 204835/788846 | - | participation_breach | ok |
| 31 | 2026-02-04 | 603,574 | 1,357 | 204,835 | 2,674,290 | 204835/603574 | - | participation_breach | ok |
| 32 | 2026-02-05 | 575,007 | 1,346 | 204,835 | 2,469,455 | 204835/575007 | - | participation_breach | ok |
| 33 | 2026-02-06 | 728,607 | 1,335 | 204,835 | 2,264,620 | 204835/728607 | - | participation_breach | ok |
| 34 | 2026-02-09 | 601,935 | 1,325 | 204,835 | 2,059,785 | 40967/120387 | - | participation_breach | ok |
| 35 | 2026-02-10 | 489,221 | 1,314 | 204,835 | 1,854,950 | 204835/489221 | - | participation_breach | ok |
| 36 | 2026-02-11 | 540,216 | 1,303 | 204,835 | 1,650,115 | 204835/540216 | - | participation_breach | ok |
| 37 | 2026-02-12 | 701,880 | 1,292 | 204,835 | 1,445,280 | 40967/140376 | - | participation_breach | ok |
| 38 | 2026-02-13 | 672,292 | 1,282 | 204,835 | 1,240,445 | 204835/672292 | - | participation_breach | ok |
| 39 | 2026-02-16 | 708,260 | 1,271 | 204,835 | 1,035,610 | 40967/141652 | - | participation_breach | ok |
| 40 | 2026-02-17 | 538,814 | 1,260 | 204,835 | 830,775 | 204835/538814 | - | participation_breach | ok |

`n/a` participation means the session supplied no usable volume (missing, zero-volume or suspended): absence of data is never rendered as zero participation.

- sessions with a block code: 5
- sessions with a participation-breach advisory: 28

## AT

Policy version 1.0; scenario tag `observed`.

**Assumptions for this section**

| Assumption | Value |
|---|---|
| order shares | 8,000,000 |
| horizon sessions | 40 |
| first replay session | 2025-12-24 |
| scenario tag | observed |
| dataset id | ds:698676b0f7507f3d9f0d95af959c8167c8fdcbe2de08221da767236b4e298b6a |
| request id | req:47bb4f9aa320d08c28259d69b69d3deb1b3aece472f77a4ffb32456e628f5913 |
| calendar version | 1.0-ph2-placeholder |
| arrival basis | ArrivalBasis.LAST_PRE_START_SESSION |
| arrival session | 2025-12-23 |
| arrival price | 1,200 kobo (NGN 12.00) |

**Policy parameters**

| Parameter | Value |
|---|---|
| policy id | AT |
| participation cap alpha | 1/10 |
| capacity multiplier kappa | 1/10 |
| trailing window W | 5 |
| minimum prior sessions m | 1 |
| equal-share sessions S | 30 |
| hard block on breach | no |
| policy version | 1.0 |

**Completion and residual**

- order shares: 8,000,000
- allocated shares across the replay: 4,072,139
- residual shares after the replay: 3,927,861 (49% of the order)
- status: **incomplete**
- the residual position is displayed alongside every figure in this section; the order is not complete.

**Per-session simulated allocation**

| t | Session date | Volume shares | Reference price | Simulated allocation q_t (shares) | Remaining after | Participation q_t/V_t | Block code | Advisories | Quality flags |
|---|---|---|---|---|---|---|---|---|---|
| 1 | 2025-12-24 | 2,390,368 | 1,200 | 0 | 8,000,000 | n/a | blocked:insufficient_history | insufficient_history | ok |
| 2 | 2025-12-25 | 2,916,067 | 1,204 | 239,036 | 7,760,964 | 34148/416581 | - | - | ok |
| 3 | 2025-12-26 | 2,522,643 | 1,207 | 265,321 | 7,495,643 | 265321/2522643 | - | participation_breach | ok |
| 4 | 2025-12-29 | 2,779,689 | 1,211 | 252,264 | 7,243,379 | 84088/926563 | - | - | ok |
| 5 | 2025-12-30 | 1,974,691 | 1,214 | 265,116 | 6,978,263 | 265116/1974691 | - | participation_breach | ok |
| 6 | 2025-12-31 | 2,193,305 | 1,218 | 252,264 | 6,725,999 | 252264/2193305 | - | participation_breach | ok |
| 7 | 2026-01-01 | 1,725,321 | 1,222 | 252,264 | 6,473,735 | 84088/575107 | - | participation_breach | ok |
| 8 | 2026-01-02 | 1,664,029 | 1,225 | 219,330 | 6,254,405 | 219330/1664029 | - | participation_breach | ok |
| 9 | 2026-01-05 | 2,870,416 | 1,229 | 197,469 | 6,056,936 | 197469/2870416 | - | - | ok |
| 10 | 2026-01-06 | 1,481,205 | 1,233 | 197,469 | 5,859,467 | 65823/493735 | - | participation_breach | ok |
| 11 | 2026-01-07 | 1,582,980 | 1,242 | 172,532 | 5,686,935 | 43133/395745 | - | participation_breach | ok |
| 12 | 2026-01-08 | 1,455,029 | 1,250 | 166,402 | 5,520,533 | 166402/1455029 | - | participation_breach | ok |
| 13 | 2026-01-09 | 1,217,132 | 1,259 | 158,298 | 5,362,235 | 11307/86938 | - | participation_breach | ok |
| 14 | 2026-01-12 | 1,071,526 | 1,268 | 148,120 | 5,214,115 | 74060/535763 | - | participation_breach | ok |
| 15 | 2026-01-13 | 1,083,833 | 1,277 | 145,502 | 5,068,613 | 145502/1083833 | - | participation_breach | ok |
| 16 | 2026-01-14 | 863,705 | 1,285 | 121,713 | 4,946,900 | 121713/863705 | - | participation_breach | ok |
| 17 | 2026-01-15 | 464,922 | 1,294 | 108,383 | 4,838,517 | 108383/464922 | - | participation_breach | ok |
| 18 | 2026-01-16 | 503,377 | 1,303 | 107,152 | 4,731,365 | 107152/503377 | - | participation_breach | ok |
| 19 | 2026-01-19 | 430,163 | 1,311 | 86,370 | 4,644,995 | 86370/430163 | - | participation_breach | ok |
| 20 | 2026-01-20 | 515,348 | 1,320 | 50,337 | 4,594,658 | 50337/515348 | - | - | ok |
| 21 | 2026-01-21 | 0 | 1,320 | 0 | 4,594,658 | n/a | blocked:no_trade | - | zero_volume, stale_reference_price |
| 22 | 2026-01-22 | 0 | 1,320 | 0 | 4,594,658 | n/a | blocked:no_trade | - | zero_volume, stale_reference_price |
| 23 | 2026-01-23 | 0 | 1,320 | 0 | 4,594,658 | n/a | blocked:no_trade | - | zero_volume, stale_reference_price |
| 24 | 2026-01-26 | 0 | 1,320 | 0 | 4,594,658 | n/a | blocked:no_trade | - | zero_volume, stale_reference_price |
| 25 | 2026-01-27 | 6,000,000 | 1,410 | 0 | 4,594,658 | 0 (no allocation) | - | - | ok |
| 26 | 2026-01-28 | n/a | n/a | 0 | 4,594,658 | n/a | blocked:missing | - | missing_row |
| 27 | 2026-01-29 | 381,714 | 1,400 | 0 | 4,594,658 | 0 (no allocation) | - | - | ok |
| 28 | 2026-01-30 | 427,743 | 1,389 | 19,085 | 4,575,573 | 19085/427743 | - | - | ok |
| 29 | 2026-02-02 | 282,807 | 1,378 | 40,472 | 4,535,101 | 40472/282807 | - | participation_breach | ok |
| 30 | 2026-02-03 | 788,846 | 1,368 | 40,472 | 4,494,629 | 20236/394423 | - | - | ok |
| 31 | 2026-02-04 | 603,574 | 1,357 | 40,472 | 4,454,157 | 20236/301787 | - | - | ok |
| 32 | 2026-02-05 | 575,007 | 1,346 | 42,774 | 4,411,383 | 14258/191669 | - | - | ok |
| 33 | 2026-02-06 | 728,607 | 1,335 | 57,500 | 4,353,883 | 57500/728607 | - | - | ok |
| 34 | 2026-02-09 | 601,935 | 1,325 | 60,357 | 4,293,526 | 20119/200645 | - | participation_breach | ok |
| 35 | 2026-02-10 | 489,221 | 1,314 | 60,357 | 4,233,169 | 60357/489221 | - | participation_breach | ok |
| 36 | 2026-02-11 | 540,216 | 1,303 | 60,193 | 4,172,976 | 60193/540216 | - | participation_breach | ok |
| 37 | 2026-02-12 | 701,880 | 1,292 | 57,500 | 4,115,476 | 2875/35094 | - | - | ok |
| 38 | 2026-02-13 | 672,292 | 1,282 | 60,193 | 4,055,283 | 60193/672292 | - | - | ok |
| 39 | 2026-02-16 | 708,260 | 1,271 | 60,193 | 3,995,090 | 8599/101180 | - | - | ok |
| 40 | 2026-02-17 | 538,814 | 1,260 | 67,229 | 3,927,861 | 67229/538814 | - | participation_breach | ok |

`n/a` participation means the session supplied no usable volume (missing, zero-volume or suspended): absence of data is never rendered as zero participation.

- sessions with a block code: 6
- sessions with a participation-breach advisory: 20

## RV [EX-POST — ex-post scenario]

Policy version 1.0; scenario tag `observed`.

> **Ex-post scenario.** This section renders an ex-post scenario, not an executable daily allocation rule: each session's allocation uses that session's *final* volume, which is only knowable after the close. Treat the numbers as a retrospectively-computed scenario for comparing what a volume-participation rule would have consumed.

**Assumptions for this section**

| Assumption | Value |
|---|---|
| order shares | 8,000,000 |
| horizon sessions | 40 |
| first replay session | 2025-12-24 |
| scenario tag | observed |
| dataset id | ds:698676b0f7507f3d9f0d95af959c8167c8fdcbe2de08221da767236b4e298b6a |
| request id | req:4f9f8c3f8030abb06ab59c39f15932e042f2547fba5144e4b94dda762f75baa0 |
| calendar version | 1.0-ph2-placeholder |
| arrival basis | ArrivalBasis.LAST_PRE_START_SESSION |
| arrival session | 2025-12-23 |
| arrival price | 1,200 kobo (NGN 12.00) |

**Policy parameters**

| Parameter | Value |
|---|---|
| policy id | RV |
| participation cap alpha | 1/10 |
| capacity multiplier kappa | 1/10 |
| trailing window W | 5 |
| minimum prior sessions m | 1 |
| equal-share sessions S | 30 |
| hard block on breach | no |
| policy version | 1.0 |

**Completion and residual**

- order shares: 8,000,000
- allocated shares across the replay: 4,574,651
- residual shares after the replay: 3,425,349 (43% of the order)
- status: **incomplete**
- the residual position is displayed alongside every figure in this section; the order is not complete.

**Per-session simulated allocation**

| t | Session date | Volume shares | Reference price | Simulated allocation q_t (shares) | Remaining after | Participation q_t/V_t | Block code | Advisories | Quality flags |
|---|---|---|---|---|---|---|---|---|---|
| 1 | 2025-12-24 | 2,390,368 | 1,200 | 239,036 | 7,760,964 | 59759/597592 | - | - | ok |
| 2 | 2025-12-25 | 2,916,067 | 1,204 | 291,606 | 7,469,358 | 41658/416581 | - | - | ok |
| 3 | 2025-12-26 | 2,522,643 | 1,207 | 252,264 | 7,217,094 | 84088/840881 | - | - | ok |
| 4 | 2025-12-29 | 2,779,689 | 1,211 | 277,968 | 6,939,126 | 92656/926563 | - | - | ok |
| 5 | 2025-12-30 | 1,974,691 | 1,214 | 197,469 | 6,741,657 | 197469/1974691 | - | - | ok |
| 6 | 2025-12-31 | 2,193,305 | 1,218 | 219,330 | 6,522,327 | 43866/438661 | - | - | ok |
| 7 | 2026-01-01 | 1,725,321 | 1,222 | 172,532 | 6,349,795 | 172532/1725321 | - | - | ok |
| 8 | 2026-01-02 | 1,664,029 | 1,225 | 166,402 | 6,183,393 | 166402/1664029 | - | - | ok |
| 9 | 2026-01-05 | 2,870,416 | 1,229 | 287,041 | 5,896,352 | 287041/2870416 | - | - | ok |
| 10 | 2026-01-06 | 1,481,205 | 1,233 | 148,120 | 5,748,232 | 29624/296241 | - | - | ok |
| 11 | 2026-01-07 | 1,582,980 | 1,242 | 158,298 | 5,589,934 | 1/10 | - | - | ok |
| 12 | 2026-01-08 | 1,455,029 | 1,250 | 145,502 | 5,444,432 | 145502/1455029 | - | - | ok |
| 13 | 2026-01-09 | 1,217,132 | 1,259 | 121,713 | 5,322,719 | 121713/1217132 | - | - | ok |
| 14 | 2026-01-12 | 1,071,526 | 1,268 | 107,152 | 5,215,567 | 53576/535763 | - | - | ok |
| 15 | 2026-01-13 | 1,083,833 | 1,277 | 108,383 | 5,107,184 | 108383/1083833 | - | - | ok |
| 16 | 2026-01-14 | 863,705 | 1,285 | 86,370 | 5,020,814 | 17274/172741 | - | - | ok |
| 17 | 2026-01-15 | 464,922 | 1,294 | 46,492 | 4,974,322 | 23246/232461 | - | - | ok |
| 18 | 2026-01-16 | 503,377 | 1,303 | 50,337 | 4,923,985 | 7191/71911 | - | - | ok |
| 19 | 2026-01-19 | 430,163 | 1,311 | 43,016 | 4,880,969 | 43016/430163 | - | - | ok |
| 20 | 2026-01-20 | 515,348 | 1,320 | 51,534 | 4,829,435 | 25767/257674 | - | - | ok |
| 21 | 2026-01-21 | 0 | 1,320 | 0 | 4,829,435 | n/a | blocked:no_trade | - | zero_volume, stale_reference_price |
| 22 | 2026-01-22 | 0 | 1,320 | 0 | 4,829,435 | n/a | blocked:no_trade | - | zero_volume, stale_reference_price |
| 23 | 2026-01-23 | 0 | 1,320 | 0 | 4,829,435 | n/a | blocked:no_trade | - | zero_volume, stale_reference_price |
| 24 | 2026-01-26 | 0 | 1,320 | 0 | 4,829,435 | n/a | blocked:no_trade | - | zero_volume, stale_reference_price |
| 25 | 2026-01-27 | 6,000,000 | 1,410 | 600,000 | 4,229,435 | 1/10 | - | - | ok |
| 26 | 2026-01-28 | n/a | n/a | 0 | 4,229,435 | n/a | blocked:missing | - | missing_row |
| 27 | 2026-01-29 | 381,714 | 1,400 | 38,171 | 4,191,264 | 38171/381714 | - | - | ok |
| 28 | 2026-01-30 | 427,743 | 1,389 | 42,774 | 4,148,490 | 14258/142581 | - | - | ok |
| 29 | 2026-02-02 | 282,807 | 1,378 | 28,280 | 4,120,210 | 4040/40401 | - | - | ok |
| 30 | 2026-02-03 | 788,846 | 1,368 | 78,884 | 4,041,326 | 39442/394423 | - | - | ok |
| 31 | 2026-02-04 | 603,574 | 1,357 | 60,357 | 3,980,969 | 60357/603574 | - | - | ok |
| 32 | 2026-02-05 | 575,007 | 1,346 | 57,500 | 3,923,469 | 57500/575007 | - | - | ok |
| 33 | 2026-02-06 | 728,607 | 1,335 | 72,860 | 3,850,609 | 72860/728607 | - | - | ok |
| 34 | 2026-02-09 | 601,935 | 1,325 | 60,193 | 3,790,416 | 60193/601935 | - | - | ok |
| 35 | 2026-02-10 | 489,221 | 1,314 | 48,922 | 3,741,494 | 48922/489221 | - | - | ok |
| 36 | 2026-02-11 | 540,216 | 1,303 | 54,021 | 3,687,473 | 18007/180072 | - | - | ok |
| 37 | 2026-02-12 | 701,880 | 1,292 | 70,188 | 3,617,285 | 1/10 | - | - | ok |
| 38 | 2026-02-13 | 672,292 | 1,282 | 67,229 | 3,550,056 | 67229/672292 | - | - | ok |
| 39 | 2026-02-16 | 708,260 | 1,271 | 70,826 | 3,479,230 | 1/10 | - | - | ok |
| 40 | 2026-02-17 | 538,814 | 1,260 | 53,881 | 3,425,349 | 53881/538814 | - | - | ok |

`n/a` participation means the session supplied no usable volume (missing, zero-volume or suspended): absence of data is never rendered as zero participation.

- sessions with a block code: 5
- sessions with a participation-breach advisory: 0

## Descriptive measures (Layer A)

Computed from the same as-of-clean dataset, not from the replay allocations.

| Measure | Value | Numerator | Sample size | Window | Missing policy | Definition | Denominator |
|---|---|---|---|---|---|---|---|
| session_coverage | 1/1 | 52 | 52 | dataset date range 2025-12-08..2026-02-17 | NULL_WHEN_ABSENT: a calendar session absent from the dataset is reported as a coverage gap (never forward-filled, never counted as a session). | Sessions present in the dataset as a fraction of the calendar sessions spanning the dataset's first and last session dates (inclusive). | calendar sessions between the first and last dataset session (inclusive) |
| zero_volume_run_count | 1 | 4 | 4 | full dataset in session order (52 sessions) | BREAK_RUN: a missing (null) volume session never extends or merges into a run; it breaks the run and is reported separately in missing_sessions. | Count of maximal runs of consecutive sessions whose supplied volume is exactly zero (confirmed no-trade), where a missing session breaks a run instead of extending it. | sessions with volume_shares == 0 (confirmed no-trade) |
| zero_volume_run_lengths | (4,) | 4 | 4 | full dataset in session order (52 sessions) | BREAK_RUN: a missing (null) volume session terminates the run it interrupts and is reported separately; it is never merged into either neighbouring run. | Length in sessions of each maximal run of consecutive confirmed-zero-volume sessions, listed in session order. | confirmed-zero-volume sessions, grouped into runs |
| volume_percentiles | 1363016/1 | 47 | 47 | full dataset (52 sessions, single cross-section) | EXCLUDE_AND_COUNT: null volumes and confirmed zero volumes are excluded from the percentile population and both excluded counts are reported in detail. | Exact percentiles p25/p50/p75/p90/p99 of supplied positive session volumes, computed as fractions with linear interpolation between order statistics. | population size: sessions with volume_shares supplied and greater than zero |
| rolling_median_volume | 672292/1 | 5 | 5 | trailing window W=5 sessions strictly preceding each session | EXCLUDE_AND_COUNT: null volumes are dropped from the window (sample_size shrinks and nulls_excluded is reported); a window with no non-null volume yields null. | Median of the 5 session volumes strictly preceding each session (nulls excluded, confirmed zeros included), taken from liquidity.exact.median_fraction. | non-null volumes inside each trailing window (sample_size per window) |
| volume_distribution | 47 | 47 | 47 | full dataset (52 sessions, single cross-section) | EXCLUDE_AND_COUNT: null volumes and confirmed zero volumes are reported separately from the histogram body and are never binned as though they were observed positive volumes. | Histogram of supplied positive session volumes over fixed 1,000,000-share bin edges with an unbounded top bin; per-bin counts are exact session counts. | population: sessions with volume_shares supplied and greater than zero |
| traded_value_coverage | 51/52 | 51 | 52 | full dataset (52 sessions) | NULL_WHEN_ABSENT: a session without a supplied traded value counts as not supplied and is never treated as a zero traded value. | Fraction of dataset sessions that supply traded_value_kobo. The value is never computed by this platform; it is only counted where the source supplied it. | total sessions in the dataset |
| deals_coverage | 51/52 | 51 | 52 | full dataset (52 sessions) | NULL_WHEN_ABSENT: a session without a supplied deals count counts as not supplied and is never treated as a zero deal count. | Fraction of dataset sessions that supply deals_count (the source trade count). It is never inferred from volume or from traded value. | total sessions in the dataset |
| implied_average_price_kobo | 85861761719/68842532 | 85,861,761,719 | 47 | full dataset (52 sessions, single cross-section) | NULL_WHEN_ABSENT: null unless traded_value_kobo and volume_shares are both supplied on the same row; rows supplying only one of the two are excluded and reported by session. | Sum of supplied traded_value_kobo divided by the sum of supplied volume_shares over rows where BOTH are supplied: an implied average of supplied traded value over supplied volume, not a VWAP benchmark. | sum of supplied volume_shares over rows where traded value and volume are both supplied |
| price_freshness_sessions | 13 | 2 | 51 | full dataset in session order (52 sessions) | BREAK_RUN: a session with no supplied close price breaks a stale run and is reported separately; a missing price is never carried forward as an unchanged one. | Sessions since the last close-price change for every session with a supplied close, with runs of an unchanged close price (stale runs) counted and bounded. | sessions with a supplied close_kobo |
| flag_census | {'missing_row': 1, 'ok': 47, 'stale_reference_price': 4, 'zero_volume': 4} | 56 | 52 | full dataset (52 sessions) | EXCLUDE_AND_COUNT: flags are additive and never removed; a session with no flag is counted as a flag-free row rather than dropped. | Count of dataset sessions carrying each quality flag, plus per-session rows. | flag instances across all dataset sessions (a session can carry several flags) |
| corporate_action_annotations | 0 | 0 | 52 | full dataset (52 sessions) | REQUIRED: annotations are produced only from supplied fields; nothing about a corporate action is inferred from price or volume behaviour. | Per-session annotations for rows whose adjustment_factor differs from 1, recording the adjustment basis alongside the adjusted close, the raw close and the supplied volume and traded value. | dataset rows with adjustment_factor != 1 |

Dataset id: ds:698676b0f7507f3d9f0d95af959c8167c8fdcbe2de08221da767236b4e298b6a

## Assumptions (all policies in this report)

| Policy | S (EW) | alpha | kappa | W | m | hard block on breach | Arrival basis | Price convention |
|---|---|---|---|---|---|---|---|---|
| EW | 30 | 1/10 | 1/10 | 5 | 1 | no | ArrivalBasis.LAST_PRE_START_SESSION | session close (reference convention, not an observed fill price) |
| HC | 30 | 1/10 | 1/10 | 5 | 1 | no | ArrivalBasis.LAST_PRE_START_SESSION | session close (reference convention, not an observed fill price) |
| AT | 30 | 1/10 | 1/10 | 5 | 1 | no | ArrivalBasis.LAST_PRE_START_SESSION | session close (reference convention, not an observed fill price) |
| RV | 30 | 1/10 | 1/10 | 5 | 1 | no | ArrivalBasis.LAST_PRE_START_SESSION | session close (reference convention, not an observed fill price) |

The reference price is the session close under the chosen convention. Reference-price-valued proceeds are a modelling choice applied uniformly to every policy in this report; they are not observed execution prices.

Arrival basis is stated explicitly per request. `PRECEDING_FIRST_ALLOCATION` is the contract default, `FIRST_REPLAY_SESSION` uses the first replayed session, and `LAST_PRE_START_SESSION` uses the last pre-start session (the demo baseline, ADR-2).

## Vocabulary and disclaimer

Locked vocabulary used throughout this report:

- **simulated allocation** — a modelled share quantity, never a fill;
- **reference-price-valued proceeds** — value at a declared reference price convention, not observed execution;
- **ex-post scenario** — a computation over final session volumes, which is only knowable after the close.

>Simulated allocations are modelled allocations, not fills. Reference-price-valued proceeds are a pricing convention, not observed execution. This is not a fill prediction, a proceeds guarantee, or a manipulation finding.
