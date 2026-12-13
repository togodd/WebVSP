# 真实浏览器评测明细 · 2026-12-13

同一模型 `deepseek-v4.1-flash`，临时项目，真实 Chromium + OpenVSP WASM + FastAPI。按**各轮当时的自动检查**记录，人工复核见[进展](PROGRESS.md)。`idle` 表示正常结束但没有通过；缺数据用 —。`工具失败` 包括重试、去重拦截等，不等于首次失败率。费用字段为 0，无实际单价，不能推断免费。超时用量从该次隔离项目的用量接口回填，调用次数来自对应线程事件；超时后没有交付验收。原始日志与项目不入库。

| 轮次 | 场景 | 自动检查/未通过时状态 | 秒 | 调用 | 工具失败 | Token | 交付 SHA-256 |
|---|---|---|---:|---:|---:|---:|---|
| baseline | trainer | paused | 440.8 | 52 | 22 | 1671462 |  |
| baseline | executive | idle | 149.9 | 12 | 1 | 436214 | e57a78fe80e6e4700484ce7f13bba14007aef6e63c7eac9aadd5f56152d1b2ac |
| v2/second | trainer | idle | 392.3 | 53 | 5 | 1947789 | e3b8e5866542543a89f82d75466e5cd41b9811c41441b9b3663dc5fd76469054 |
| v2/second | executive | 超时 | ≥480 | 37 | 2 | 1633730 |  |
| v2/mission | school | idle | 35.5 | 3 | 0 | 65367 |  |
| v2/mission | plateau | 通过 | 27.3 | 2 | 0 | 43685 |  |
| v2/mission | floats | idle | 18.3 | 2 | 0 | 39763 |  |
| v3/audit1 | school | 通过 | 34.2 | 2 | 0 | 55963 |  |
| v3/audit1 | plateau | 通过 | 29.3 | 2 | 0 | 43594 |  |
| v3/audit1 | floats | 通过 | 19 | 2 | 0 | 40438 |  |
| v3/audit1 | charter | 通过 | 20.2 | 2 | 0 | 40783 |  |
| v4/third | trainer | 通过 | 334.2 | 40 | 14 | 1323666 | 5c1792ba824cd5e0b58aa6de4d29f98d9bffd12c1904e013fdcefd146abcdc04 |
| v5/regress | a2 | 通过 | 35.2 | 2 | 0 | 36942 |  |
| v5/regress | d3 | idle | 34.4 | 1 | 0 | 41236 |  |
| v5/audit | school | 通过 | 43.8 | 3 | 0 | 65763 |  |
| v5/audit | plateau | 通过 | 24.4 | 2 | 0 | 41667 |  |
| v5/audit | charter | idle | 15.2 | 1 | 0 | 29843 |  |
| v5/audit | floats | 通过 | 20 | 2 | 0 | 40391 |  |
| v5/audit | retrofit | 通过 | 20.3 | 2 | 0 | 40747 |  |
| v5/audit | handoff | idle | 42.5 | 4 | 0 | 94529 |  |
| v5/visual | executive | 超时 | ≥480 | 30 | 3 | 1405849 |  |
| v5/visual | trainer | 通过 | 438.7 | 42 | 13 | 1699113 | 83481494b6911c9ae331f33809a88f1994ecdd765ddf4133b8df14e4c11f0518 |
| v6/audit | charter | idle | 18.6 | 2 | 0 | 40391 |  |
| v6/audit | handoff | idle | 37.5 | 4 | 0 | 97242 |  |
| v6/audit | retrofit | 通过 | 27.1 | 2 | 0 | 41246 |  |
| v6/audit | school | 通过 | 32.5 | 3 | 0 | 66733 |  |
| v6/audit | d3 | idle | 27.4 | 1 | 0 | 41729 |  |
| v6/visual | executive | 超时 | ≥480 | 42 | 22 | 1991512 |  |
| v7/audit | charter | idle | 16.4 | 1 | 0 | 30033 |  |
| v7/audit | handoff | idle | 50.7 | 4 | 0 | 97759 |  |
| v7/audit | retrofit | 通过 | 20.3 | 2 | 0 | 40625 |  |
| v7/audit | school | idle | 41.5 | 3 | 0 | 66655 |  |
| v7/audit | plateau | 通过 | 27.3 | 2 | 0 | 42712 |  |
| v7/audit | floats | 通过 | 23.2 | 2 | 0 | 40808 |  |
| v7/visual | executive | 通过 | 331.2 | 27 | 12 | 1083942 | a00a7abaf66803fbf1b5976964b73a1dcd5d32917092d656dfb6fce3c44a2d47 |
| v7/visual | trainer | 通过 | 285.7 | 26 | 2 | 978520 | 6e2eabbe15ff0b2188c26cc996fa85ff8f797cdb572df7ab65221ebca5d2e777 |
| v8/audit | handoff | 通过 | 48.6 | 5 | 0 | 111703 |  |
| v8/audit | rebalance | 通过 | 17.3 | 1 | 0 | 29460 |  |
| v8/audit | charter | idle | 23.4 | 2 | 0 | 40591 |  |
| v8/audit | retrofit | 通过 | 25.3 | 2 | 0 | 40763 |  |
| v8/audit | school | idle | 35.4 | 3 | 0 | 66047 |  |
| v8/audit | plateau | 通过 | 32.4 | 2 | 0 | 44054 |  |
| v8/audit | floats | 通过 | 19.3 | 2 | 0 | 40750 |  |
| v8/visual | d3 | idle | 31.7 | 0 | 0 | 30960 |  |
| v9/audit | charter | idle | 30.4 | 4 | 1 | 61964 |  |
| v9/audit | school | 通过 | 46.2 | 5 | 1 | 87300 |  |
| v9/audit | dispatch | 通过 | 23.3 | 3 | 0 | 51685 |  |
| v9/audit | handoff | 通过 | 60.4 | 5 | 0 | 112132 |  |
| v9/audit | rebalance | 通过 | 17.4 | 1 | 0 | 29753 |  |
| v10/audit | charter | idle | 15.4 | 2 | 0 | 40293 |  |
| v10/audit | school | 通过 | 29.4 | 3 | 0 | 63965 |  |
| v10/audit | dispatch | 通过 | 23.3 | 2 | 0 | 41674 |  |
| v10/audit | plateau | 通过 | 24.3 | 2 | 0 | 42751 |  |
| v11/audit | charter | idle | 19.3 | 2 | 0 | 40125 |  |
| v11/audit | school | 通过 | 32.1 | 3 | 0 | 63988 |  |
| v11/audit | dispatch | 通过 | 29.1 | 3 | 0 | 51898 |  |
| v11/audit | handoff | 通过 | 58.4 | 5 | 0 | 114110 |  |
| v11/audit | rebalance | 通过 | 22.3 | 2 | 0 | 40209 |  |
| v11/audit | plateau | 通过 | 31.4 | 3 | 0 | 54391 |  |
| v11/audit | floats | 通过 | 22.3 | 2 | 0 | 41370 |  |
| v11/audit | retrofit | 通过 | 26.3 | 2 | 0 | 41373 |  |
| v11/visual | executive | 超时 | ≥480 | 37 | 15 | 1676468 |  |
| v12/audit | charter | 通过 | 16.5 | 2 | 0 | 40890 |  |
| v12/audit | ferry | idle | 13 | 2 | 0 | 40548 |  |
| v12/audit | dispatch | 通过 | 25.4 | 3 | 0 | 51847 |  |
| v12/audit | school | 通过 | 26.4 | 3 | 0 | 67070 |  |
| v12/audit | handoff | 通过 | 44.3 | 5 | 0 | 119908 |  |
| v12/audit | rebalance | idle | 15.1 | 1 | 0 | 30161 |  |
| v12/audit | retrofit | 通过 | 21.3 | 2 | 0 | 41898 |  |
| v12/audit | plateau | 通过 | 23.3 | 2 | 0 | 43450 |  |
| v12/audit | floats | 通过 | 20.4 | 2 | 0 | 41892 |  |
| v12/visual | trainer | idle | 291.6 | 36 | 4 | 1404986 | 4f6ef7bdbbc934129dc1f25803483c183d608ff9ac7ecc77bc747fec97443ab9 |
| v13/audit | ferry | 通过 | 18.6 | 2 | 0 | 40748 |  |
| v13/audit | charter | 通过 | 15.3 | 2 | 0 | 40984 |  |
| v13/audit | shuttles | idle | 15.3 | 2 | 0 | 40106 |  |
| v13/audit | dispatch | 通过 | 24.4 | 3 | 0 | 53061 |  |
| v13/audit | school | 通过 | 28.4 | 3 | 0 | 66182 |  |
| v13/visual | d3 | idle | 31.4 | 0 | 0 | 32255 |  |
| v13/visual | a2 | 通过 | 26.5 | 1 | 0 | 22675 |  |
| v14/audit | shuttles | idle | 24.4 | 4 | 0 | 62045 |  |
| v14/audit | strips | 通过 | 21.3 | 3 | 0 | 50783 |  |
| v14/audit | rebalance | 通过 | 22.4 | 2 | 0 | 41029 |  |
| v14/audit | handoff | 通过 | 38.6 | 4 | 0 | 101921 |  |
| v14/audit | ferry | 通过 | 14.3 | 2 | 0 | 40920 |  |
| v14/audit | charter | 通过 | 23.4 | 2 | 0 | 41496 |  |
| v14/audit | dispatch | 通过 | 21.4 | 2 | 0 | 41670 |  |
| v14/audit | school | 通过 | 35.5 | 4 | 1 | 79855 |  |
| v14/audit | retrofit | 通过 | 24.4 | 2 | 0 | 41956 |  |
| v14/audit | plateau | idle | 35.4 | 3 | 0 | 54997 |  |
| v14/audit | floats | 通过 | 24.2 | 2 | 0 | 42038 |  |
| v14/visual | executive | idle | 125.2 | 11 | 2 | 416956 |  |
| v15/audit | shuttles | 通过 | 23.7 | 3 | 0 | 51175 |  |
| v15/audit | strips | 通过 | 26.4 | 3 | 0 | 51382 |  |
| v15/audit | ferry | 通过 | 16.4 | 2 | 0 | 40888 |  |
| v15/audit | charter | 通过 | 20.4 | 2 | 0 | 41360 |  |
| v15/audit | rebalance | 通过 | 20.4 | 2 | 0 | 41067 |  |
| v15/audit | handoff | 通过 | 52.7 | 5 | 0 | 119774 |  |
| v15/audit | dispatch | 通过 | 23.4 | 2 | 0 | 41497 |  |
| v15/audit | school | 通过 | 34.6 | 3 | 0 | 66372 |  |
| v15/audit | retrofit | 通过 | 26.4 | 2 | 0 | 41814 |  |
| v15/audit | plateau | 通过 | 25.4 | 2 | 0 | 42921 |  |
| v15/audit | floats | 通过 | 23.5 | 2 | 0 | 41934 |  |
| v16/audit | shoreline | idle | 16.4 | 2 | 0 | 41669 |  |
| v16/audit | placard | 通过 | 16.3 | 2 | 0 | 41067 |  |
| v16/audit | standby | idle | 16.3 | 3 | 0 | 52117 |  |
| v16/visual | trainer | idle | 296.8 | 40 | 2 | 1463409 | db183da1efbeea81803fb957e7f8ca7ff0413906810605e7d01f6b08aad8e513 |
| v17/audit | retrofit | idle | 20.5 | 2 | 0 | 41971 |  |
| v17/audit | plateau | 通过 | 23.5 | 3 | 0 | 53871 |  |
| v17/audit | school | 通过 | 24.4 | 3 | 0 | 66776 |  |
| v17/audit | standby | 通过 | 16.1 | 3 | 0 | 52409 |  |
| v17/audit | placard | 通过 | 17.4 | 2 | 0 | 41337 |  |
| v17/audit | shoreline | 通过 | 17.5 | 3 | 0 | 53181 |  |
| v18/audit | standby | idle | 24.5 | 3 | 0 | 53236 |  |
| v18/audit | rentals | 通过 | 15.3 | 2 | 0 | 40826 |  |
| v18/audit | shuttles | idle | 18.4 | 2 | 0 | 40843 |  |
| v18/audit | strips | idle | 15.4 | 2 | 0 | 41436 |  |
| v18/audit | dispatch | 通过 | 19.4 | 3 | 1 | 53570 |  |
| v18/audit | shoreline | idle | 18.3 | 2 | 0 | 42237 |  |
| v18/audit | placard | 通过 | 20.4 | 2 | 0 | 41296 |  |
| v18/audit | retrofit | 通过 | 24.4 | 2 | 0 | 42395 |  |
| v18/audit | school | 通过 | 30.5 | 3 | 0 | 67446 |  |
| v18/audit | plateau | 通过 | 25.4 | 2 | 0 | 43412 |  |
| v18/check | powerchain | 通过 | 19.5 | 2 | 0 | 42570 |  |
| v19/audit | standby | 通过 | 24.5 | 3 | 0 | 54422 |  |
| v19/audit | strips | 通过 | 23.3 | 3 | 0 | 52695 |  |
| v19/audit | shuttles | 通过 | 18.4 | 2 | 0 | 40873 |  |
| v19/audit | rentals | 通过 | 18.3 | 2 | 0 | 40822 |  |
| v19/audit | powerchain | 通过 | 26.4 | 2 | 0 | 43245 |  |
| v19/audit | shoreline | idle | 21.4 | 2 | 0 | 42255 |  |
| v19/audit | dispatch | idle | 17.3 | 2 | 0 | 42094 |  |
| v20/audit | crossing | 通过 | 16.5 | 2 | 0 | 41066 |  |
| v20/audit | standby | 通过 | 25.4 | 4 | 0 | 65703 |  |
| v20/audit | shuttles | 通过 | 28.6 | 5 | 1 | 75921 |  |
| v20/audit | strips | 通过 | 26.4 | 3 | 0 | 52122 |  |
| v20/audit | rentals | 通过 | 18.4 | 2 | 0 | 41116 |  |
| v20/audit | shoreline | 通过 | 17.4 | 2 | 0 | 42367 |  |
| v20/audit | plateau | 通过 | 22.6 | 2 | 0 | 43466 |  |
| v20/audit | powerchain | idle | 19.4 | 2 | 0 | 43743 |  |
| v20/audit | school | 通过 | 31.2 | 4 | 0 | 80204 |  |
| v20/check | retrofit | 通过 | 22.6 | 2 | 0 | 42576 |  |
| v20/check | dispatch | 通过 | 19.4 | 2 | 0 | 42331 |  |
| v20/check | placard | 通过 | 21.5 | 2 | 0 | 41699 |  |
| v20/check | charter | 通过 | 19.4 | 2 | 0 | 42101 |  |
| v20/check | ferry | 通过 | 18.4 | 2 | 0 | 41802 |  |
| v20/check | rebalance | 通过 | 18.4 | 2 | 0 | 41785 |  |
| v20/check | handoff | 通过 | 43.8 | 5 | 0 | 117785 |  |
| v20/check | floats | 通过 | 20.4 | 2 | 0 | 42670 |  |
| v21/audit | powerchain | 通过 | 19.5 | 2 | 0 | 42796 |  |
| v21/audit | towplane | 通过 | 15.3 | 2 | 0 | 41610 |  |
| v21/audit | floats | 通过 | 23.4 | 3 | 1 | 55199 |  |
| v21/check | towplane | 通过 | 16.4 | 2 | 0 | 41612 |  |
| v21/check | powerchain | 通过 | 19.4 | 2 | 0 | 42733 |  |
| v21/check | standby | 通过 | 24.4 | 4 | 0 | 65400 |  |

有回执的累计用量：26,254,016 token，共 153 次场景运行。各轮为不同版本和题集，不能合成一次发布通过率。
