# Contributing to DenkiBridge

DenkiBridge へのコントリビューションを歓迎します。バグ報告、機能提案、Pull Request の際は以下のガイドラインをご確認ください。

## 開発環境のセットアップとテスト

```bash
cd denkibridge
python3 -m venv .venv
.venv/bin/pip install -e ".[dev]"
.venv/bin/pytest
```

実機ドングルがない環境でも、`WISUN_MOCK=true` により全機能の動作確認が可能です。

## プルリクエスト前の必須チェック

コミット・プルリクエスト前に、以下の 2 つがパスすることを確認してください。

```bash
# 1. バージョン整合チェック（exit 0）
python3 tools/version_check.py

# 2. 全件単体テスト PASS
cd denkibridge && .venv/bin/pytest
```

## ブランチ戦略とリリース手順

常設ブランチは `main` 1 本のみのトランクベース運用を採用しています（`develop` ブランチは設けません）。

| 場面 | ブランチ / 操作 | CI・Docker Hub への反映 |
|---|---|---|
| 小規模な修正・ドキュメント更新 | `main` へ直接コミット＆push | テスト（`ci.yml`）のみ実行。Docker Hub へはプッシュしない（`:edge` が必要な場合は `docker.yml` を手動実行） |
| 機能追加・大きな変更・並行作業 | 短命ブランチ（`feat/<内容>`, `fix/<内容>`）で作業し、`main` へマージ後にブランチ削除 | PR 時はテスト（`ci.yml`）のみ実行。Docker Hub へはプッシュしない |
| 安定版リリース | `main` 上でバージョン更新し、SemVer タグ `vX.Y.Z` を push | ソース版数とタグの一致検証・テスト通過後、Docker Hub に `:X.Y.Z`・`:X.Y`・`:latest`・`:sha-<7桁>` を公開（プレリリース `-rc.1` 等は `:latest` を更新しない） |

### リリース手順（SemVer: `X.Y.Z`）

- パッチ（`1.0.x`）: 後方互換のあるバグ修正・小調整
- マイナー（`1.x.0`）: 後方互換のある機能追加・設定項目追加
- メジャー（`x.0.0`）: 設定ファイルや MQTT 契約の破壊的変更

```bash
# 1. 4 ファイルのバージョンを一括更新（pyproject.toml / __init__.py / config.yaml / Dockerfile）
python3 tools/bump_version.py 1.0.1

# 2. バージョン整合・全単体テストを確認
python3 tools/version_check.py
cd denkibridge && .venv/bin/pytest && cd ..

# 3. コミットしてタグを push（GitHub Actions から Docker Hub へ自動公開）
git commit -am "v1.0.1 リリース"
git tag v1.0.1
git push origin main --tags
```

## コントリビューション時の必須ルール

1. **個人情報・実機情報をコミットしない**
   - Bルート認証 ID / パスワード、スマートメーターの MAC / IPv6 アドレス / PAN ID、自宅 IP、MQTT パスワード等は、コード・設定ファイル・テスト・ドキュメント・コミットメッセージのいずれにも含めないでください。
   - テストやサンプル設定には、RFC 5737 / RFC 3849 等に準拠した明らかなダミー値を使用してください。
2. **第三者の資料・仕様書の無断転載を行わない**
   - 電力会社、エコーネットコンソーシアム、無線モジュールメーカー（テセラ・テクノロジー、スカイリー・ネットワークス等）が配布する規格書・マニュアル PDF・図表・コマンド一覧表をそのまま転載・同梱しないでください。
3. **電波法・スマートメーター負荷への配慮**
   - 920MHz 帯の送信時間制限（10% デューティ比 / ARIB STD-T108）およびスマートメーターへの過負荷を避けるため、極端に短いポーリング間隔や送信制限を無視する変更は行わないでください。
4. **バージョン整合とテストの通過**
   - Pull Request 作成前に `tools/version_check.py` と `pytest` がすべてパスすることを確認してください。

## ライセンス

本リポジトリへ提供されたコントリビューションは、[MIT License](LICENSE) の下で公開されることに同意したものとみなされます。
