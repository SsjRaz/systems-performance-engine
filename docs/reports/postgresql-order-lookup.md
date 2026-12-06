# Why the customer order lookup slowed down

The same Spring Boot request took **2.50 ms** on the indexed revision and **13.21 ms** on the candidate. Both returned the expected summary for customer 42 from **240,000 identical PostgreSQL orders**.

| Observation | Indexed revision | Candidate |
| --- | ---: | ---: |
| HTTP latency, median of six instance means | 2.50 ms | 13.21 ms |
| Database execution per completed operation in diagnostic runs | 0.216 ms | 9.712 ms |
| Plan observed on `public.orders` | Bitmap index scan using `orders_by_customer`, then heap scan | Parallel sequential scan |

The unprofiled study’s median paired latency increase was **462.5%**. Its exact median interval was **+379.8% to +566.9%**. In two additional pairs, database execution increased by **9.319** and **9.673 ms per operation**. PostgreSQL chose a different plan after the candidate applied arithmetic to the customer ID in the query predicate.

The order lookup is the leading suspect. Restoring the indexable predicate and repeating the unprofiled study would test its causal contribution. The unchanged-revision control was inconclusive and skipped diagnosis.

The experiment ran on one Linux x86-64 VM. Fresh database instances had matching logical dataset fingerprints. The diagnostic measurements include the verification GET and each completed timed GET. SQL parameters and credentials are absent from the exported diagnosis. The archive includes the original manifests, native observations, plan structures and checksums. [Measurements and replay instructions](https://github.com/SsjRaz/systems-performance-engine/blob/c8bf6374308601ee4dd41468f96a03486d12417a/docs/STUDY.md#replay-the-measured-examples)
