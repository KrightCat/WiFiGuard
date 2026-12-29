# 离线回归测试

在 Windows 项目根目录运行全部测试。

```powershell
py -3.11 -m unittest discover -s tests
```

只检查公共版的默认策略时可以运行下面的命令。

```powershell
py -3.11 -m unittest discover -s tests -p test_public_defaults.py
```

测试使用模拟网络数据。提交新用例时请使用虚构的网络名称和地址，避免包含个人配置或真实日志。
