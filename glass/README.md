# WebView2 界面

`index.html` 是主窗口入口，`tray.html` 是系统托盘菜单入口。样式和脚本随程序本地分发。修改后可从项目根目录运行主窗口与托盘自检。

```powershell
py -3.11 main.py --glass-self-test --report glass.log
py -3.11 main.py --tray-self-test --report tray.log
```
