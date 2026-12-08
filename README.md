# DenkiBridge

日本の低圧スマート電力量メータ（ECHONET Lite クラス `0x0288`）から Wi-SUN Route-B（**テセラ・テクノロジー RL7023 Stick-D/IPS**）経由で取得可能な全プロパティを読み取り、**Home Assistant（MQTT Discovery + LWT）** および **Web UI（HA Ingress / スタンドアロン両対応）** へ提供するブリッジアプリです。

## 特徴

- **長期安定稼働向けの自己修復設計**:
  - `EVENT 26/27/28/29`（PANA セッション切断）や連続タイムアウトを検知し、キャッシュ済みチャンネルでの高速再接続 → 失敗時はフルスキャンを指数バックオフ付きで自動実行。
  - 920MHz 帯 10% 送信時間制限（`EVENT 32/33`）を検知して送信を自動待機。
  - ECHONET Lite の `TID` 厳密照合および無効値（`0x7FFFFFFE`, `0x7FFE`, `0xFFFFFFFE`）の安全な `None` 処理。
- **ECHONET Lite `0x0288` 全取得対応**:
  - 接続時に `0x9F`（Get プロパティマップ）を読み取り、サポートされている機器情報・係数・単位・瞬時電力（`0xE7`）・瞬時電流（`0xE8`）・正/逆方向積算電力量（`0xE0`/`0xE3`）・定時積算電力量（`0xEA`/`0xEB`）・30分履歴（`0xE2`/`0xE4`/`0xEC`）を取得。
- **Home Assistant 完全対応**:
  - MQTT Discovery（Energy Dashboard 対応）＋ LWT（`denkibridge/status`）＋ Supervisor MQTT 自動検出 ＋ Ingress Web UI。
- **スタンドアロン Web アプリとしても動作**:
  - MQTT なしでも `http://localhost:8099` でリアルタイムダッシュボード・30分履歴グラフ・イベントログを利用可能。
  - `WISUN_MOCK=true` で実機ドングルなしでも全機能の動作確認が可能。

## クイックスタート（スタンドアロン / モックモード）

```bash
cp .env.example .env
# 実機なしで動作確認する場合は .env で WISUN_MOCK=true を設定
docker compose up --build
```

ブラウザで `http://localhost:8099` を開くとダッシュボードが表示されます。

## Home Assistant アドオンとしての導入

1. Home Assistant の **設定 → アドオン → アドオンストア → 右上メニュー「リポジトリ」** に本リポジトリを登録します。
2. 「DenkiBridge」をインストールし、構成タブで `wisun_port` / `wisun_bid` / `wisun_pwd` を設定して起動します。
3. サイドバーの「DenkiBridge」から Ingress Web UI を確認でき、MQTT 連携済みの場合は自動でエンティティが登録されます。

## Docker Hub へのビルド・Push（バージョン表記）

GitHub Actions（`.github/workflows/docker.yml`）に `DOCKERHUB_USERNAME` / `DOCKERHUB_TOKEN` シークレットを設定すると、マルチアーキテクチャ（`linux/amd64`, `linux/arm64`）イメージが自動公開されます。

- **`main` ブランチへのプッシュ**: CI テスト（`.github/workflows/ci.yml`）のみ実行し、Docker ビルドは行いません
- **`vX.Y.Z` タグのプッシュ（SemVer）**: ソース版数とタグの一致検証およびテスト通過後、`:X.Y.Z`・`:X.Y`・`:latest`・`:sha-<7桁>` を公開（`-rc.1` 等のプレリリースは `:latest` を更新しません）
- **手動実行（`workflow_dispatch`）**: `main` ブランチから手動実行した場合に `:edge`・`:sha-<7桁>` を公開します

ビルド時に `APP_VERSION` が引き渡され、OCI イメージラベル（`org.opencontainers.image.version`）および Web UI 上のバージョン表示（例: `v1.0.0` / `edge`）に自動で反映されます。

バージョン管理には `tools/` 配下の補助スクリプトを利用してください（ブランチ戦略・リリース手順の詳細は [CONTRIBUTING.md](CONTRIBUTING.md) を参照）：

| スクリプト | 用途 |
|---|---|
| `tools/version_check.py` | `denkibridge/pyproject.toml`・`denkibridge/app/__init__.py`・`denkibridge/config.yaml`・`denkibridge/Dockerfile` のバージョン一致検査（`--tag` で Git タグ照合） |
| `tools/bump_version.py` | 上記 4 ファイルのバージョン番号を一括更新（例: `python3 tools/bump_version.py 1.0.1`） |

## 開発・テスト

```bash
cd denkibridge
python3 -m venv .venv
.venv/bin/pip install -e ".[dev]"
.venv/bin/pytest
```

コントリビューション時のルールは [CONTRIBUTING.md](CONTRIBUTING.md)、セキュリティ上の注意事項は [SECURITY.md](SECURITY.md) を参照してください。

## 免責事項・ご利用上の注意

- **非公式ソフトウェア**: 本ソフトウェアは個人開発の非公式オープンソースソフトウェアであり、東京電力パワーグリッド株式会社をはじめとする一般送配電事業者、一般社団法人エコーネットコンソーシアム、テセラ・テクノロジー株式会社、株式会社スカイリー・ネットワークス、Wi-SUN Alliance とは一切関係ありません。
- **認証・サポート対象外**: 本ソフトウェアおよび市販 USB ドングルを用いた構成は、エコーネットコンソーシアムの「ECHONET Lite 認証」「SMA 認証」等を取得した公式 HEMS 機器ではありません。一般送配電事業者のサポートおよび動作保証の対象外です。
- **利用者の自己責任**: Bルートサービス（電力メーター情報発信サービス）の利用申込み、認証 ID・パスワードの取得および適切な管理、ならびに本ソフトウェアの導入・運用は、すべて利用者自身の責任において行ってください。本ソフトウェアの利用により生じた通信障害、機器の不具合、データ欠損、その他の損害について、開発者は一切の責任を負いません。
- **電波法およびスマートメーター負荷への配慮**: 日本国内で技術基準適合証明（技適）を取得済みの Wi-SUN ドングルを適切に使用してください。また、920MHz 帯特定小電力無線の送信時間制限（ARIB STD-T108 に基づく 1 時間あたり 10% のデューティ比制限）およびスマートメーターへの負荷保護のため、ポーリング間隔を過度に短く改変しないでください（30 秒以上を推奨）。

## 商標について

- 「ECHONET」「ECHONET Lite」は、一般社団法人エコーネットコンソーシアムの登録商標です。
- 「Wi-SUN」は、Wi-SUN Alliance の登録商標です。
- その他、本リポジトリに記載されている会社名、製品名、サービス名等は各社の登録商標または商標です。

## ライセンス

本プロジェクトは [MIT License](LICENSE) の下で公開されています。
