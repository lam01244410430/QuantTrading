# Momentum, version 1

For one symbol, let C[t] be the close of bar t in chronological input order.
The period p is an integer from 1 through 500, inclusive.

At t >= p, momentum is C[t] / C[t - p] - 1. The result is a decimal fraction
(0.10 means a 10% gain). A loss produces a negative result. Equal endpoint
closes produce zero. The first p outputs are null. If there are p or fewer
bars, all outputs are null.

Every supplied bar requires a positive finite close. A missing close key
raises KeyError, and a null close raises TypeError, including in warmup.
The period counts supplied bars. The function does not insert bars for
missing timestamps or use other fields.
