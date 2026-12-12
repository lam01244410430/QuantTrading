# Volatility, version 1

For one symbol, let C[t] be the close of bar t in chronological input order.
The period p is an integer from 2 through 500, inclusive.

Define r[j] = ln(C[j] / C[j - 1]). At t >= p, let m be the arithmetic mean
of r[t - p + 1] through r[t]. Volatility is sqrt(sum((r[j] - m)^2) / (p - 1)),
with the sum over those p returns. This is the sample
standard deviation of per-bar log returns, a dimensionless fraction without
annualization or percent scaling. Equal returns give zero. The first p
outputs are null. If there are p or fewer bars, all outputs are null.

Every supplied bar requires a positive finite close. A missing close key
raises KeyError, and a null close raises TypeError, including in warmup.
Returns use adjacent supplied bars. The function does not insert bars for
missing timestamps or use other fields.
