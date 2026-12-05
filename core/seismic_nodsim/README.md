# Seismic-NODSIM V2.0.0

地震建网、全隐式黑油求解、ES-MDA、CPU 持久进程池及独立软件接入。

```powershell
python -m pip install .
python -m unittest discover -s tests -v
nodsim run configs/blackoil60.json --output runs/blackoil60
```

接入流程见 `HANDOVER.md`。公开函数和 HTTP 路由见 `API_REFERENCE.md`。输入单位与输出轴见 `DATA_SCHEMA.md`。
