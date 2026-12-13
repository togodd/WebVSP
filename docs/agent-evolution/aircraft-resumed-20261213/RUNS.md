# 逐次结果 · 独立项目

自动列是原始 E2E 驱动判断，并非工程验收结论。S 是工作区保存文件，C 是末候选；只展示 SHA-256 前八位。回执后的括号内为错误数。

| 场景 | 组别 | 终态 | 自动 | 秒 | 回执（错） | Token | 文件 | 重开长×宽×高 m |
|---|---|---|---|---:|---:|---:|---|---|
| cycle1-trainer | trainer | step_limit | 未过 | 332.9 | 54（7） | 1,937,015 | C ff2c6758 | 7.640 × 11.790 × 3.318 |
| cycle1e-executive | executive | idle | 过 | 189.5 | 17（2） | 767,001 | S d93a3489 | 14.415 × 15.582 × 3.593 |
| coreB1-b1 | core | step_limit | 未过 | 391.2 | 53（2） | 2,145,769 | C c2ac8348 | 8.756 × 9.904 × 2.890 |
| coreA1-a1 | core | idle | 过 | 39.6 | 3（0） | 65,192 | C b5aa749d | 76.377 × 73.134 × 18.069 |
| coreA2-a2 | core | idle | 过 | 22.5 | 1（0） | 23,233 | C 675b5814 | 7.500 × 7.494 × 1.200 |
| coreA3-a3 | core | idle | 未过 | 170.5 | 21（13） | 659,855 | C 9268c53a | 11.500 × 16.820 × 3.829 |
| coreB2-b2 | core | driver_error | 未过 | 117.7 | 12（1） | 382,735 | S 0b47aaa1 | 40.794 × 43.980 × 8.863 |
| cycle2-trainer | interrupted | environment_cancelled | 中断 | 75.4 | 13（0） | 282,064 | C 1415e1e9 | 7.325 × 11.978 × 3.213 |
| cycle2e-executive | interrupted | environment_cancelled | 中断 | 130.1 | 12（5） | 318,945 | C f795fa5f | 14.021 × 15.582 × 3.593 |
| coreB3-b3 | interrupted | environment_cancelled | 中断 | 58.3 | 11（0） | 268,232 | S 3dfd9e5b | 8.300 × 16.980 × 1.810 |
| repeat2-trainer | trainer | idle | 过 | 256.3 | 42（2） | 1,494,519 | S 6a77f0cb | 7.300 × 9.582 × 2.335 |
| repeat2e-executive | executive | provider | 未过 | 353.8 | 26（4） | 1,152,268 | C 194bf402 | 15.714 × 15.582 × 4.083 |
| repeatB3-b3 | core | idle | 未过 | 89.8 | 16（0） | 581,955 | S 04469b23 | 8.300 × 16.980 × 1.880 |
| coreC1-c1 | core | idle | 未过 | 109.9 | 18（3） | 494,219 | C 01349f57 | 7.500 × 10.496 × 2.350 |
| coreC2-c2 | core | idle | 过 | 123.6 | 25（6） | 1,012,476 | C fc6f2c18 | 1.631 × 2.664 × 0.677 |
| coreD1-d1 | core | idle | 未过 | 103.1 | 7（4） | 151,456 | C f0701ed2 | 7.400 × 11.996 × 1.328 |
| cycle3-trainer | trainer | idle | 未过 | 260.9 | 47（16） | 1,858,681 | S 6251d869 | 7.548 × 11.928 × 2.483 |
| cycle3e-executive | executive | runner_timeout | 未过 | 482.2 | 37（15） | 1,759,781 | C 7c760f14 | 15.600 × 15.588 × 3.713 |
| coreD2-d2 | core | idle | 过 | 49.4 | 7（1） | 149,361 | C 70ce3e71 | 5.200 × 10.596 × 0.944 |
| coreD3-d3 | core | idle | 未过 | 23.5 | 0（0） | 33,285 | — | — |
| civil-civil | civil | step_limit | 未过 | 257.2 | 55（8） | 2,242,988 | S e06be774 | 30.000 × 13.594 × 3.625 |
| old1-estuary | known | provider | 未过 | 86.4 | 8（2） | 213,796 | C ce12eda3 | 8.251 × 12.596 × 3.880 |
| old2-courier | known | idle | 过 | 101.9 | 16（0） | 554,011 | S 5c6e9fb9 | 5.600 × 7.798 × 2.184 |
| old3-tandem | known | idle | 过 | 89.3 | 19（2） | 530,324 | S b10a24cd | 7.300 × 14.782 × 1.930 |
| old4-orchard | known | step_limit | 未过 | 322.2 | 53（5） | 1,895,711 | S 5080bf60 | 7.600 × 12.386 × 3.405 |
| new01-twirl | blind | idle | 过 | 109.2 | 14（5） | 589,601 | S b26da8a9 | 6.470 × 7.600 × 1.881 |
| new02-stratus | blind | idle | 过 | 80.8 | 12（2） | 341,131 | S b70d2bd1 | 36.568 × 29.938 × 8.950 |
| new03-balance | blind | idle | 未过 | 75.3 | 16（0） | 458,919 | S a0b94619 | 7.655 × 11.996 × 2.793 |
| new04-pocket | blind | idle | 过 | 58.2 | 11（0） | 300,889 | S fbd251e4 | 4.371 × 7.596 × 1.201 |
| new05-lagoon | blind | idle | 过 | 452.3 | 45（9） | 1,933,013 | S 3e4fe52c | 8.873 × 13.194 × 3.140 |
| new06-pedal | blind | idle | 过 | 84.8 | 20（0） | 488,007 | S 26b3de7f | 6.255 × 28.996 × 1.419 |
| new07-cirrus | blind | idle | 过 | 152.3 | 18（4） | 727,528 | S c18202dd | 16.000 × 17.580 × 4.300 |
| new08-sickle | blind | idle | 过 | 205.9 | 41（8） | 1,652,909 | S cd6f2221 | 6.600 × 11.594 × 1.720 |
| new09-linden | blind | idle | 过 | 412.8 | 40（13） | 1,702,444 | S f3ccff40 | 2.868 × 3.598 × 1.003 |
| new10-clean | blind | idle | 过 | 277.1 | 43（16） | 2,015,706 | S f70d87fc | 7.848 × 10.568 × 2.700 |
