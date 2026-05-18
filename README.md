# GitHub Trending Weekly

每周一自动推送 GitHub 涨星最快的 Top 10 项目到你的 Gmail。

## 配置方法

Fork/Clone 这个仓库后，需要在 GitHub 仓库 Settings → Secrets and variables → Actions 中添加以下 Secrets：

| Secret 名称 | 值 |
|------------|-----|
| `GMAIL_USER` | `wozhenniupi1@gmail.com` |
| `GMAIL_APP_PASS` | Gmail 应用专用密码（16位，无空格） |
| `RECIPIENT` | `wozhenniupi1@gmail.com` |

## 工作原理

- 每周一早上 7:00 UTC（北京时间 15:00）自动运行
- 使用 GitHub Search API + GitHub Trending 页面获取数据
- 发送 HTML 格式邮件到你的 Gmail
- 也可以在 GitHub Actions 页面手动触发运行

## 手动测试

```bash
python send_trending.py --dry-run          # 预览邮件内容
python send_trending.py                    # 实际发送
```
