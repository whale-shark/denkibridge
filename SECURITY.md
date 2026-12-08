# Security Policy

## 脆弱性の報告

セキュリティ上の脆弱性を発見された場合は、公開 Issue には記載せず、GitHub の **Security Advisories（Private vulnerability reporting）** 機能を利用して非公開でご報告ください。

## Issue・PR 投稿時の注意事項

Issue や Pull Request、ログを投稿する際は、以下の機密情報・個人情報が一切含まれていないことを必ず確認してください。

- Bルート認証 ID（`WISUN_BID`）およびパスワード（`WISUN_PWD`）
- スマートメーターの MAC アドレス、IPv6 アドレス、PAN ID、製造番号
- 自宅ネットワークの IP アドレス、ホスト名、SSID
- MQTT ブローカーのユーザー名・パスワード・トークン
- Home Assistant のアクセストークンや URL

ログや設定例を共有する場合は、必ずダミー値（例：`00000000000000000000000000000000`、`DUMMYPASS123`、`192.0.2.10` 等）に置き換えてください。
