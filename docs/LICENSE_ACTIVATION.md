# LocalHighlightStudio 离线许可证操作说明

自 `1.0.4` 起，正式安装包使用离线 Ed25519 签名许可证，不再接受旧版 `AIHC-` 激活码。客户包仅包含验签公钥，绝不包含签发私钥、HMAC 密钥、发码器或签发台账。

## 客户激活

1. 启动软件后会显示“软件激活”。点击“复制”，将完整本机机器码发送给授权方。
2. 授权方使用机器码签发并返回以 `LHS1.` 开头的激活文本；不需要导出或提交申请文件。
3. 将激活文本粘贴到软件中并点击“立即激活”。
4. 验签、设备绑定、版本范围与有效期均通过后，软件会立即解锁。重装后在同一设备重新粘贴同一激活文本即可恢复。

若看到“属于另一台设备”“已到期”或“激活文本无效”，请重新复制机器码并联系授权方。

## 授权方签发

`license_issuer/` 是独立的内部工具源码，必须单独构建为 `LicenseIssuer.exe` 并保存在受控设备上，不能放入客户安装包。

1. 由密钥保管人提供与客户版内置公钥匹配、口令加密的 PKCS#8 Ed25519 私钥。首次初始化使用 `tools/provision_release_license_key.py` 在授权方电脑创建私钥；它不会把私钥或口令写入仓库。
2. 运行 `python license_issuer/build_issuer.py` 构建内部工具。
3. 在工具中选择私钥、每次输入口令、粘贴客户提供的完整机器码，再填写客户名称、订单号、类型和到期时间。
4. 点击“签发并复制激活文本”，将激活文本发送给客户；工具会把签发记录写入内部 SQLite 台账。

私钥、口令、恢复材料和台账不得提交 Git、云盘公开链接或客户安装包。私钥轮换后必须把新增的公钥编入客户版本再发布。

## 开发与发布

- 未冻结的源码开发运行自动跳过授权；任何 PyInstaller 正式包均不可跳过。
- 任意 PyInstaller 正式包都强制授权，并忽略用户 `.env` 与 `LICENSE_DEV_SKIP`。
- 发布前执行：

```powershell
python tools\build_release.py verify-license-contract --flavor release
python -m pytest tests\test_license_crypto.py tests\test_license_policy.py tests\test_release_license_contract.py -q
```

完整设计与验收标准见 [生产版软件激活与发码器完整执行方案](20260729-生产版软件激活与发码器完整执行方案.md)。
