# X 族端到端调用链验证
10/10 通过。
| 步骤 | 结果 | 说明 |
|---|---|---|
| server_health | PASS | "" |
| families_X_VX | PASS | ["ALL", "MIX", "NA", "P", "V", "VX", "X"] |
| api_models_x_count | PASS | 36 |
| import_spectrum | PASS | [{"ok": true, "id": "X_E2E_synthetic", "duplicate": true, "notes": ["表头在第 1 行，分隔符=','", "手动指定虚部符号（取反）", "内容重复，已跳过（沿用首次导入）"]}] |
| panel_fit_X | PASS | {"ok": true, "state": "done", "done": 1, "errors": []} |
| candidate_rows | PASS | {"n": 3} |
| circuit_plot | PASS | {"status": 200, "bytes": 42298} |
| session_save | PASS | {"ok": true, "name": "session_20261214_155343_16sp_16res_X_E2E_validation.json", "path": "D:\\bmdrt_fit\\results\\session_20261214_155343_16sp_16res_X_E2E_validation.json", "n_spec |
| session_reload | PASS | {"ok": true, "source": "session_20261214_155343_16sp_16res_X_E2E_validation.json", "mode": "merge", "loaded_spectra": 16, "loaded_results": 16, "new_spectra": 0, "new_results": 0,  |
| export | PASS | {"status": 200, "bytes": 42639} |
