# Benchmark Comparison Results

Configuration: **8 cars**, **60 floors**, **capacity 12**, **500 requests/run** (Poisson rate `0.75`/tick), averaged over **3 seed(s)** (`[0, 1, 2]`).

## Traffic Patterns × Schedulers (dwell=0)

| Pattern | Scheduler | Mean Wait | p95 Wait | Max Wait | Mean Total | p95 Total | Full Denials |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| up_peak | round_robin | 53.4 | 104.7 | 116.7 | 81.7 | 142.0 | 0.0 |
| up_peak | nearest | 90.0 | 309.7 | 451.3 | 118.3 | 338.8 | 347.3 |
| up_peak | zoned | 27.6 | 66.4 | 111.3 | 55.9 | 115.7 | 0.0 |
| up_peak | marginal_cost | 32.9 | 54.7 | 59.3 | 61.2 | 99.7 | 0.0 |
| up_peak | marginal_cost_a2 | 32.9 | 54.7 | 59.3 | 61.2 | 99.7 | 0.0 |
| down_peak | round_robin | 52.6 | 106.0 | 120.3 | 80.9 | 142.4 | 0.3 |
| down_peak | nearest | 31.6 | 114.8 | 448.7 | 59.9 | 132.0 | 58.7 |
| down_peak | zoned | 29.7 | 81.1 | 156.3 | 58.0 | 128.0 | 2.7 |
| down_peak | marginal_cost | 17.0 | 47.0 | 69.0 | 45.3 | 96.7 | 0.3 |
| down_peak | marginal_cost_a2 | 16.3 | 45.4 | 62.3 | 44.6 | 95.7 | 0.0 |
| lunch | round_robin | 52.2 | 104.0 | 116.7 | 81.3 | 140.7 | 0.0 |
| lunch | nearest | 15.5 | 68.8 | 126.0 | 44.6 | 97.1 | 9.3 |
| lunch | zoned | 28.7 | 80.7 | 109.0 | 57.9 | 131.3 | 0.0 |
| lunch | marginal_cost | 8.8 | 22.7 | 47.3 | 38.0 | 69.7 | 0.0 |
| lunch | marginal_cost_a2 | 8.8 | 23.3 | 47.3 | 38.0 | 69.7 | 0.0 |
| inter_floor | round_robin | 54.1 | 103.7 | 116.3 | 74.7 | 130.7 | 0.0 |
| inter_floor | nearest | 15.3 | 68.4 | 115.3 | 35.9 | 87.4 | 0.0 |
| inter_floor | zoned | 32.4 | 76.3 | 109.3 | 52.9 | 103.4 | 0.0 |
| inter_floor | marginal_cost | 9.5 | 25.0 | 56.3 | 30.1 | 59.3 | 0.0 |
| inter_floor | marginal_cost_a2 | 9.8 | 27.0 | 56.3 | 30.4 | 59.7 | 0.0 |

## Traffic Patterns × Schedulers (dwell=1)

| Pattern | Scheduler | Mean Wait | p95 Wait | Max Wait | Mean Total | p95 Total | Full Denials |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| up_peak | round_robin | 58.7 | 117.3 | 176.7 | 92.0 | 160.4 | 1.0 |
| up_peak | nearest | 108.1 | 342.4 | 544.7 | 142.0 | 374.6 | 381.7 |
| up_peak | zoned | 30.6 | 76.4 | 108.7 | 62.5 | 128.1 | 2.3 |
| up_peak | marginal_cost | 30.1 | 54.4 | 73.0 | 64.0 | 110.3 | 0.0 |
| up_peak | marginal_cost_a2 | 31.4 | 53.0 | 59.3 | 65.6 | 110.0 | 0.0 |
| down_peak | round_robin | 58.7 | 118.3 | 232.0 | 92.0 | 160.0 | 2.3 |
| down_peak | nearest | 37.2 | 145.2 | 480.3 | 70.1 | 166.8 | 68.0 |
| down_peak | zoned | 35.5 | 88.0 | 238.3 | 67.5 | 138.4 | 5.3 |
| down_peak | marginal_cost | 19.2 | 53.0 | 96.3 | 51.2 | 109.4 | 2.7 |
| down_peak | marginal_cost_a2 | 18.2 | 51.7 | 74.0 | 50.7 | 109.0 | 0.7 |
| lunch | round_robin | 57.4 | 115.7 | 129.7 | 90.0 | 156.4 | 0.0 |
| lunch | nearest | 29.3 | 135.1 | 202.3 | 62.6 | 157.4 | 35.0 |
| lunch | zoned | 29.9 | 85.8 | 118.3 | 61.9 | 138.4 | 0.0 |
| lunch | marginal_cost | 12.6 | 32.4 | 66.7 | 45.1 | 82.0 | 0.0 |
| lunch | marginal_cost_a2 | 12.1 | 35.4 | 59.0 | 45.1 | 84.4 | 0.3 |
| inter_floor | round_robin | 62.2 | 123.7 | 140.7 | 86.8 | 158.3 | 0.0 |
| inter_floor | nearest | 23.0 | 95.7 | 148.0 | 48.6 | 117.0 | 0.3 |
| inter_floor | zoned | 39.8 | 93.0 | 125.7 | 65.7 | 124.7 | 0.0 |
| inter_floor | marginal_cost | 16.0 | 39.7 | 93.3 | 40.6 | 78.4 | 0.0 |
| inter_floor | marginal_cost_a2 | 12.8 | 32.0 | 58.7 | 37.9 | 75.7 | 0.0 |

## Express Hybrid Bank vs Standard All-Floor Bank (`up_peak`, `dwell=1`)

| Bank | Scheduler | Mean Wait | p95 Wait | Max Wait | Mean Total | Full Denials |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| standard | nearest | 108.1 | 342.4 | 544.7 | 142.0 | 381.7 |
| standard | marginal_cost | 30.1 | 54.4 | 73.0 | 64.0 | 0.0 |
| standard | marginal_cost_a2 | 31.4 | 53.0 | 59.3 | 65.6 | 0.0 |
| express_hybrid | nearest | 58.5 | 194.0 | 601.3 | 91.9 | 159.7 |
| express_hybrid | marginal_cost | 24.1 | 56.4 | 110.7 | 57.1 | 0.0 |
| express_hybrid | marginal_cost_a2 | 24.3 | 55.7 | 97.3 | 57.4 | 0.0 |

## Fairness Exponent Sweep (`up_peak`, `dwell=1`)

| Alpha | Mean Wait | p95 Wait | Max Wait | Mean Total | p95 Total | Full Denials |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| 1 | 30.1 | 54.4 | 73.0 | 64.0 | 110.3 | 0.0 |
| 1.25 | 32.9 | 54.7 | 65.0 | 67.0 | 111.3 | 0.0 |
| 1.5 | 32.5 | 54.3 | 59.0 | 66.8 | 110.7 | 0.0 |
| 2 | 31.4 | 53.0 | 59.3 | 65.6 | 110.0 | 0.0 |
| 3 | 31.6 | 53.4 | 61.7 | 65.9 | 110.0 | 0.0 |

## Safety & Resilience Scenarios (`lunch`, `dwell=1`)

| Scenario | Scheduler | Mean Wait | p95 Wait | Max Wait | Reassigned | Stuck | Evacuated | Recall Ticks |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| normal | nearest | 29.3 | 135.1 | 202.3 | 0.0 | 0.0 | 0.0 | 0.0 |
| normal | zoned | 29.9 | 85.8 | 118.3 | 0.0 | 0.0 | 0.0 | 0.0 |
| normal | marginal_cost | 12.6 | 32.4 | 66.7 | 0.0 | 0.0 | 0.0 | 0.0 |
| normal | marginal_cost_a2 | 12.1 | 35.4 | 59.0 | 0.0 | 0.0 | 0.0 | 0.0 |
| one_car_down | nearest | 23.8 | 116.4 | 201.3 | 0.0 | 1.3 | 0.0 | 0.0 |
| one_car_down | zoned | 31.8 | 88.0 | 118.3 | 0.7 | 0.7 | 0.0 | 0.0 |
| one_car_down | marginal_cost | 12.6 | 31.0 | 51.0 | 0.7 | 2.0 | 0.0 | 0.0 |
| one_car_down | marginal_cost_a2 | 12.9 | 34.7 | 57.0 | 2.0 | 2.7 | 0.0 | 0.0 |
| inspection | nearest | 26.3 | 131.1 | 236.0 | 2.0 | 0.0 | 0.0 | 0.0 |
| inspection | zoned | 31.4 | 87.0 | 118.3 | 2.0 | 0.0 | 0.0 | 0.0 |
| inspection | marginal_cost | 13.1 | 32.4 | 55.3 | 0.3 | 0.0 | 0.0 | 0.0 |
| inspection | marginal_cost_a2 | 12.1 | 30.7 | 57.3 | 0.3 | 0.0 | 0.0 | 0.0 |
| fire_drill | nearest | 53.4 | 202.4 | 357.0 | 14.7 | 0.0 | 33.3 | 36.0 |
| fire_drill | zoned | 41.4 | 118.7 | 218.3 | 26.0 | 0.0 | 21.0 | 46.0 |
| fire_drill | marginal_cost | 22.7 | 87.6 | 150.3 | 7.3 | 0.0 | 28.0 | 42.7 |
| fire_drill | marginal_cost_a2 | 21.8 | 85.1 | 145.0 | 6.3 | 0.0 | 32.7 | 41.7 |
