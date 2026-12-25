import React, { useEffect, useRef, useState } from 'react';
import {
  CheckCircle2,
  FileKey,
  KeyRound,
  Lock,
  ShieldCheck,
  Trash2,
  X,
  Zap,
} from 'lucide-react';
import { api } from '../api';
import { KalshiBalanceSummary, KalshiStatusResponse } from '../types';

interface Props {
  isOpen: boolean;
  onClose: () => void;
  status: KalshiStatusResponse | null;
  onSaved: (nextStatus: KalshiStatusResponse, msg: string) => void;
}

export const KalshiAccountModal: React.FC<Props> = ({
  isOpen,
  onClose,
  status,
  onSaved,
}) => {
  const [env, setEnv] = useState<'prod' | 'demo'>(status?.env || 'prod');
  const [apiKeyId, setApiKeyId] = useState<string>('');
  const [privateKeyPem, setPrivateKeyPem] = useState<string>('');
  const [maxOrderUsd, setMaxOrderUsd] = useState<string>(String(status?.max_order_usd ?? 100));
  const [maxDailyUsd, setMaxDailyUsd] = useState<string>(
    String(status?.max_daily_exposure_usd ?? 301)
  );
  const [paperBankrollUsd, setPaperBankrollUsd] = useState<string>(
    String(status?.paper_bankroll_usd ?? 1000)
  );
  const [submitting, setSubmitting] = useState<boolean>(false);
  const [deleting, setDeleting] = useState<boolean>(false);
  const [feedback, setFeedback] = useState<{
    ok: boolean;
    text: string;
    balance?: KalshiBalanceSummary | null;
  } | null>(null);
  const fileInputRef = useRef<HTMLInputElement | null>(null);

  useEffect(() => {
    if (!isOpen || !status) return;
    setEnv(status.env || 'prod');
    setMaxOrderUsd(String(status.max_order_usd ?? 100));
    setMaxDailyUsd(String(status.max_daily_exposure_usd ?? 301));
    setPaperBankrollUsd(String(status.paper_bankroll_usd ?? 1000));
    setFeedback(null);
  }, [isOpen, status]);

  if (!isOpen) return null;

  const handleUploadPemFile = (e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0];
    if (!file) return;
    const reader = new FileReader();
    reader.onload = () => {
      if (typeof reader.result === 'string') {
        setPrivateKeyPem(reader.result);
      }
    };
    reader.readAsText(file);
    e.target.value = '';
  };

  const handleSaveAndTest = async (e: React.FormEvent) => {
    e.preventDefault();
    setSubmitting(true);
    setFeedback(null);
    try {
      const res = await api.saveKalshiConfig({
        api_key_id: apiKeyId.trim() || undefined,
        private_key_pem: privateKeyPem.trim() || undefined,
        env,
        max_order_usd: Math.max(1, Number(maxOrderUsd) || 100),
        max_daily_exposure_usd: Math.max(1, Number(maxDailyUsd) || 301),
        paper_bankroll_usd: Math.max(10, Number(paperBankrollUsd) || 1000),
        test_connection: true,
      });
      setApiKeyId('');
      setPrivateKeyPem('');
      setFeedback({
        ok: res.connection_verified || !res.status.connected,
        text: res.message,
        balance: res.balance,
      });
      onSaved(res.status, res.message);
    } catch (err: unknown) {
      setFeedback({
        ok: false,
        text: err instanceof Error ? err.message : 'خطا در ذخیره یا تست کلید Kalshi API',
      });
    } finally {
      setSubmitting(false);
    }
  };

  const handleDeleteKey = async () => {
    setDeleting(true);
    setFeedback(null);
    try {
      const res = await api.deleteKalshiConfig();
      setApiKeyId('');
      setPrivateKeyPem('');
      setFeedback({ ok: true, text: res.message });
      onSaved(res.status, res.message);
    } catch (err: unknown) {
      setFeedback({
        ok: false,
        text: err instanceof Error ? err.message : 'خطا در پاک کردن کلید ذخیره‌شده',
      });
    } finally {
      setDeleting(false);
    }
  };

  return (
    <div
      dir="rtl"
      data-testid="kalshi-account-modal"
      className="fixed inset-0 z-50 bg-slate-900/45 backdrop-blur-[2px] flex items-center justify-center p-4"
    >
      <div className="w-full max-w-2xl bg-white border border-slate-200 rounded-2xl shadow-2xl overflow-hidden text-slate-900">
        {/* Header */}
        <div className="px-5 py-3.5 bg-slate-900 text-white flex items-center justify-between">
          <div className="flex items-center gap-2">
            <KeyRound className="w-4 h-4 text-amber-400" />
            <h3 className="text-sm font-extrabold">
              تنظیمات امن حساب Kalshi Trade API v2 (Ed25519 / RSA-PSS) و سقف ریسک
            </h3>
          </div>
          <button
            type="button"
            onClick={onClose}
            className="p-1 rounded-lg hover:bg-slate-800 text-slate-300"
          >
            <X className="w-4 h-4" />
          </button>
        </div>

        <form onSubmit={handleSaveAndTest} className="p-5 space-y-4 max-h-[84vh] overflow-y-auto text-xs">
          {/* Current Status Banner */}
          <div className="rounded-xl p-3 bg-slate-50 border border-slate-200 flex flex-wrap items-center justify-between gap-2">
            <div className="flex flex-wrap items-center gap-2">
              <Lock className="w-4 h-4 text-emerald-700 shrink-0" />
              <span className="font-bold text-slate-800">وضعیت کلید فعلی:</span>
              {status?.connected ? (
                <>
                  <span className="px-2 py-0.5 rounded bg-emerald-100 text-emerald-900 border border-emerald-300 font-extrabold">
                    متصل ({status.key_type})
                  </span>
                  <span className="font-mono font-bold text-slate-700 ltr-num bg-white border border-slate-300 rounded px-2 py-0.5">
                    Key: {status.masked_key_id}
                  </span>
                  <span className="text-[11px] text-slate-500">
                    ({status.credential_source === 'volume_file' ? 'والیوم پایدار 0600' : 'متغیر محیطی'})
                  </span>
                </>
              ) : (
                <span className="px-2 py-0.5 rounded bg-sky-100 text-sky-900 border border-sky-300 font-bold">
                  بدون کلید (تابلوی عمومی زنده + حالت Dry-Run فعال)
                </span>
              )}
            </div>

            {status?.connected && status.credential_source === 'volume_file' && (
              <button
                type="button"
                disabled={deleting}
                onClick={handleDeleteKey}
                data-testid="kalshi-delete-key-btn"
                className="px-2.5 py-1 rounded-lg bg-rose-50 hover:bg-rose-100 border border-rose-300 text-rose-800 font-bold inline-flex items-center gap-1 disabled:opacity-50"
              >
                <Trash2 className="w-3.5 h-3.5" />
                <span>پاک کردن کلید از سرور</span>
              </button>
            )}
          </div>

          {/* Environment Toggle */}
          <div className="space-y-1.5">
            <label className="block font-extrabold text-slate-800">محیط اتصال صرافی کالشی:</label>
            <div className="grid grid-cols-1 sm:grid-cols-2 gap-2">
              <button
                type="button"
                onClick={() => setEnv('prod')}
                className={`p-2.5 rounded-xl border text-right transition ${
                  env === 'prod'
                    ? 'border-emerald-600 bg-emerald-50/70 text-emerald-950 font-extrabold'
                    : 'border-slate-200 bg-white text-slate-600 hover:bg-slate-50'
                }`}
              >
                <div className="flex items-center justify-between">
                  <span>Production (حساب واقعی کالشی)</span>
                  <span className="font-mono text-[10px] px-1.5 py-0.5 rounded bg-emerald-600 text-white">
                    PROD
                  </span>
                </div>
                <div className="font-mono text-[10px] text-slate-500 ltr-num mt-1">
                  external-api.kalshi.com/trade-api/v2
                </div>
              </button>

              <button
                type="button"
                onClick={() => setEnv('demo')}
                className={`p-2.5 rounded-xl border text-right transition ${
                  env === 'demo'
                    ? 'border-sky-600 bg-sky-50/70 text-sky-950 font-extrabold'
                    : 'border-slate-200 bg-white text-slate-600 hover:bg-slate-50'
                }`}
              >
                <div className="flex items-center justify-between">
                  <span>Demo Sandbox (محیط تست کالشی)</span>
                  <span className="font-mono text-[10px] px-1.5 py-0.5 rounded bg-sky-600 text-white">
                    DEMO
                  </span>
                </div>
                <div className="font-mono text-[10px] text-slate-500 ltr-num mt-1">
                  external-api.demo.kalshi.co/trade-api/v2
                </div>
              </button>
            </div>
          </div>

          {/* API Key ID & Private Key PEM */}
          <div className="space-y-3 rounded-xl border border-slate-200 p-3.5 bg-slate-50/60">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <span className="font-extrabold text-slate-800">
                احراز هویت نامتقارن (تشخیص خودکار کلید <span className="ltr-num">Ed25519</span> و{' '}
                <span className="ltr-num">RSA-PSS</span>):
              </span>
              <input
                ref={fileInputRef}
                type="file"
                accept=".pem,.key,.txt"
                onChange={handleUploadPemFile}
                className="hidden"
              />
              <button
                type="button"
                onClick={() => fileInputRef.current?.click()}
                className="px-2.5 py-1 rounded-lg border border-slate-300 bg-white hover:bg-slate-100 font-bold text-slate-800 inline-flex items-center gap-1"
              >
                <FileKey className="w-3.5 h-3.5 text-amber-600" />
                <span>بارگذاری فایل کلید (.pem / .key)</span>
              </button>
            </div>

            <div>
              <label className="block text-[11px] font-bold text-slate-700 mb-1">
                شناسه کلید (Kalshi API Key ID):
              </label>
              <input
                dir="ltr"
                type="text"
                value={apiKeyId}
                onChange={(e) => setApiKeyId(e.target.value)}
                placeholder={
                  status?.masked_key_id
                    ? `کلید فعلی: ${status.masked_key_id} (فقط برای تغییر وارد کنید)`
                    : 'e.g. a952c1b0-xxxx-xxxx-xxxx-xxxxxxxxa608c'
                }
                data-testid="kalshi-key-id-input"
                className="w-full px-3 py-2 rounded-lg bg-white border border-slate-300 font-mono text-xs text-slate-900 focus:outline-none focus:ring-1 focus:ring-amber-500"
              />
            </div>

            <div>
              <label className="block text-[11px] font-bold text-slate-700 mb-1">
                کلید خصوصی PEM (هرگز در مرورگر یا پاسخ API بازگردانده نمی‌شود · ذخیره با مجوز{' '}
                <span className="ltr-num">0600</span>):
              </label>
              <textarea
                dir="ltr"
                rows={4}
                value={privateKeyPem}
                onChange={(e) => setPrivateKeyPem(e.target.value)}
                placeholder="-----BEGIN PRIVATE KEY-----&#10;...&#10;-----END PRIVATE KEY-----"
                data-testid="kalshi-pem-textarea"
                className="w-full px-3 py-2 rounded-lg bg-white border border-slate-300 font-mono text-[11px] text-slate-900 focus:outline-none focus:ring-1 focus:ring-amber-500"
              />
            </div>
          </div>

          {/* Risk Caps & Paper Bankroll */}
          <div className="grid grid-cols-1 sm:grid-cols-3 gap-3">
            <div>
              <label className="block text-[11px] font-bold text-slate-700 mb-1">
                سقف ریسک هر سفارش (Max Order $):
              </label>
              <input
                dir="ltr"
                type="number"
                min={1}
                step="1"
                value={maxOrderUsd}
                onChange={(e) => setMaxOrderUsd(e.target.value)}
                data-testid="kalshi-max-order-input"
                className="w-full px-3 py-2 rounded-lg bg-white border border-slate-300 font-mono font-bold text-xs"
              />
            </div>

            <div>
              <label className="block text-[11px] font-bold text-slate-700 mb-1">
                سقف ریسک روزانه (Max Daily $):
              </label>
              <input
                dir="ltr"
                type="number"
                min={1}
                step="1"
                value={maxDailyUsd}
                onChange={(e) => setMaxDailyUsd(e.target.value)}
                data-testid="kalshi-max-daily-input"
                className="w-full px-3 py-2 rounded-lg bg-white border border-slate-300 font-mono font-bold text-xs"
              />
            </div>

            <div>
              <label className="block text-[11px] font-bold text-slate-700 mb-1">
                سرمایه کیف‌پول کاغذی (Dry-Run $):
              </label>
              <input
                dir="ltr"
                type="number"
                min={10}
                step="1"
                value={paperBankrollUsd}
                onChange={(e) => setPaperBankrollUsd(e.target.value)}
                data-testid="kalshi-paper-bankroll-input"
                className="w-full px-3 py-2 rounded-lg bg-white border border-slate-300 font-mono font-bold text-xs"
              />
            </div>
          </div>

          {/* Feedback Alert */}
          {feedback && (
            <div
              className={`rounded-xl p-3 border flex items-start gap-2 ${
                feedback.ok
                  ? 'bg-emerald-50 border-emerald-300 text-emerald-950'
                  : 'bg-rose-50 border-rose-300 text-rose-950'
              }`}
            >
              <CheckCircle2
                className={`w-4 h-4 shrink-0 mt-0.5 ${
                  feedback.ok ? 'text-emerald-700' : 'text-rose-700'
                }`}
              />
              <div className="space-y-1">
                <div className="font-bold">{feedback.text}</div>
                {feedback.balance && (
                  <div className="font-mono text-[11px] ltr-num">
                    Cash: ${feedback.balance.balance_dollars.toFixed(2)} | Portfolio: $
                    {feedback.balance.portfolio_value_dollars.toFixed(2)}
                  </div>
                )}
              </div>
            </div>
          )}

          {/* Footer Actions */}
          <div className="pt-2 border-t border-slate-200 flex flex-wrap items-center justify-between gap-2">
            <div className="inline-flex items-center gap-1 text-[11px] text-slate-500">
              <ShieldCheck className="w-3.5 h-3.5 text-emerald-600" />
              <span>قفل ایمنی پیش‌فرض سیستم همواره روی حالت Dry-Run است.</span>
            </div>

            <div className="flex items-center gap-2">
              <button
                type="button"
                onClick={onClose}
                className="px-3.5 py-2 rounded-lg border border-slate-300 font-bold text-slate-700 hover:bg-slate-50"
              >
                بستن
              </button>
              <button
                type="submit"
                disabled={submitting}
                data-testid="kalshi-save-test-btn"
                className="px-4 py-2 rounded-lg bg-slate-900 hover:bg-slate-800 text-amber-300 font-extrabold inline-flex items-center gap-1.5 disabled:opacity-50 shadow-xs"
              >
                <Zap className="w-3.5 h-3.5" />
                <span>{submitting ? 'در حال ذخیره و تست امضا...' : 'ذخیره + تست اتصال و امضا'}</span>
              </button>
            </div>
          </div>
        </form>
      </div>
    </div>
  );
};
