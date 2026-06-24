# Left Filter Shadow Evaluation

- Source signals: 46
- Cost assumption: 20.0 bps subtracted from horizon returns
- Return definition: buy at order-date open, exit at close of the Nth trading session including entry day.

## Cohort Summary

| cohort | signals | with_price | n_h5 | win_h5_pct | avg_h5_pct | net_avg_h5_pct | avg_mfe_h5_pct | avg_mae_h5_pct | n_h10 | win_h10_pct | avg_h10_pct | net_avg_h10_pct |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| blocked_buy_open | 10 | 10 | 9 | 55.56 | 3.4292 | 3.2292 | 8.6364 | -3.8795 | 8 | 50.0 | -0.3423 | -0.5423 |
| executed_buy_open | 33 | 33 | 32 | 59.38 | 2.3686 | 2.1686 | 7.1645 | -4.8407 | 30 | 66.67 | 5.5977 | 5.3977 |
| executed_delayed_buy_open | 3 | 3 | 3 | 100.0 | 8.6972 | 8.4972 | 9.969 | -2.2871 | 3 | 66.67 | 3.2987 | 3.0987 |

## Blocked Reason Flags

| reason_flag | signals | with_price | n_h5 | win_h5_pct | avg_h5_pct | net_avg_h5_pct | avg_mfe_h5_pct | avg_mae_h5_pct | n_h10 | win_h10_pct | avg_h10_pct | net_avg_h10_pct |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| aqi_red | 5 | 5 | 4 | 75.0 | 6.7988 | 6.5988 | 11.9494 | -4.1204 | 3 | 66.67 | -3.3643 | -3.5643 |
| cross_section | 1 | 1 | 0 |  |  |  |  |  | 0 |  |  |  |
| efr_red | 4 | 4 | 4 | 25.0 | -0.4824 | -0.6824 | 5.7012 | -4.1958 | 4 | 25.0 | 0.0266 | -0.1734 |
| efr_rfr_red | 2 | 2 | 2 | 50.0 | 4.5314 | 4.3314 | 10.5948 | -7.871 | 2 | 50.0 | -6.8619 | -7.062 |
| holding_loss_pressure | 1 | 1 | 0 |  |  |  |  |  | 0 |  |  |  |
| industry_crowding | 1 | 1 | 0 |  |  |  |  |  | 0 |  |  |  |
| industry_low_coverage | 1 | 1 | 0 |  |  |  |  |  | 0 |  |  |  |
| no_obvious_abnormality | 1 | 1 | 1 | 100.0 | 5.597 | 5.397 | 7.1254 | -1.6509 | 1 | 100.0 | 7.2478 | 7.0478 |
| tsi_red_streak | 3 | 3 | 3 | 66.67 | 3.9838 | 3.7838 | 10.0909 | -4.9249 | 2 | 50.0 | -8.3677 | -8.5678 |

## Notes

- This is an event-quality shadow test, not a full portfolio simulation with capital constraints and exits.
- Recent signals without enough forward bars are counted in signal totals but excluded from that horizon's return metrics.
- Small samples should be treated as directional evidence only.
