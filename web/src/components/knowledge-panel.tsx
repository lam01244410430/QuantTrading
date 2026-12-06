"use client";

import { useCallback, useEffect, useState, type FormEvent } from "react";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";
import {
  isKnowledgeSourceId,
  validateKnowledgeAsk,
  validateKnowledgeSource,
} from "@/lib/knowledge-contract";
import { useI18n } from "@/components/locale-provider";
import { tError, type Translate } from "@/lib/i18n/translate";
import { formatDateTime } from "@/lib/format";
import { tStatus } from "@/lib/i18n/translate";
import type {
  KnowledgeAnswer,
  KnowledgeCitation,
  KnowledgeQuery,
  KnowledgeSource,
  KnowledgeStatus,
} from "@/lib/types";

type KnowledgeResponse<T> = { ok: true } & T;

async function request<T>(path: string, init?: RequestInit): Promise<KnowledgeResponse<T>> {
  const response = await fetch(path, {
    ...init,
    cache: "no-store",
    credentials: "same-origin",
    headers: init?.body ? { "Content-Type": "application/json" } : undefined,
  });
  if (response.status === 204) return { ok: true } as KnowledgeResponse<T>;
  let payload: Record<string, unknown> = {};
  try {
    payload = await response.json();
  } catch {
    throw new Error("Knowledge service returned an invalid response");
  }
  if (!response.ok || payload.ok !== true) {
    throw new Error(typeof payload.error === "string" ? payload.error : "Knowledge request failed");
  }
  return payload as KnowledgeResponse<T>;
}

function domain(url: string): string {
  try {
    return new URL(url).hostname;
  } catch {
    return url;
  }
}

export function knowledgeAnswerText(answer: string, citations: KnowledgeCitation[], t: Translate): string {
  return citations.length === 0 ? t("kb.noContext") : answer;
}


export function AnswerWithCitations({
  answer,
  citations,
}: {
  answer: string;
  citations: KnowledgeCitation[];
}) {
  const citationNumbers = new Set(citations.map((citation) => citation.n));
  const citationLink = (number: number, label: string, key: string) => (
    <a
      key={key}
      href={`#knowledge-citation-${number}`}
      className="font-semibold text-[var(--accent)] underline underline-offset-2"
    >
      {label}
    </a>
  );
  return (
    <p className="whitespace-pre-wrap leading-relaxed">
      {answer.split(/(\[\d+(?:\s*,\s*\d+)*\])/g).map((part, index) => {
        const citation = /^\[(\d+(?:\s*,\s*\d+)*)\]$/.exec(part);
        if (!citation) return <span key={`${index}-${part}`}>{part}</span>;

        const tokens = citation[1].split(/(\s*,\s*)/);
        const numbers = tokens.filter((_, tokenIndex) => tokenIndex % 2 === 0);
        if (numbers.length === 1) {
          const number = Number(numbers[0]);
          return citationNumbers.has(number)
            ? citationLink(number, part, `${part}-${index}`)
            : <span key={`${index}-${part}`}>{part}</span>;
        }

        return (
          <span key={`${index}-${part}`}>
            [
            {tokens.map((token, tokenIndex) => {
              const number = Number(token);
              if (!Number.isInteger(number)) return token;
              return citationNumbers.has(number)
                ? citationLink(number, token, `${index}-${tokenIndex}`)
                : <span key={`${index}-${tokenIndex}`}>{token}</span>;
            })}
            ]
          </span>
        );
      })}
    </p>
  );
}

export function KnowledgePanel() {
  const { t, locale } = useI18n();
  const [status, setStatus] = useState<KnowledgeStatus | null>(null);
  const [sources, setSources] = useState<KnowledgeSource[]>([]);
  const [queries, setQueries] = useState<KnowledgeQuery[]>([]);
  const [question, setQuestion] = useState("");
  const [sourceUrl, setSourceUrl] = useState("");
  const [answer, setAnswer] = useState<KnowledgeAnswer | null>(null);
  const [loading, setLoading] = useState(true);
  const [asking, setAsking] = useState(false);
  const [savingSource, setSavingSource] = useState(false);
  const [busySource, setBusySource] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);

  const refresh = useCallback(async () => {
    setLoading(true);
    try {
      const [statusResult, sourceResult, queryResult] = await Promise.all([
        request<{ firecrawl_configured: boolean; vertex_configured: boolean; sources_ready: number; chunks: number }>(
          "/api/knowledge/status",
        ),
        request<{ sources: KnowledgeSource[] }>("/api/knowledge/sources"),
        request<{ queries: KnowledgeQuery[] }>("/api/knowledge/queries?limit=10"),
      ]);
      setStatus({
        firecrawl_configured: statusResult.firecrawl_configured,
        vertex_configured: statusResult.vertex_configured,
        sources_ready: statusResult.sources_ready,
        chunks: statusResult.chunks,
      });
      setSources(sourceResult.sources);
      setQueries(queryResult.queries);
      setError(null);
    } catch (caught) {
      setError(caught instanceof Error ? tError(t, caught.message) : t("kb.err.load"));
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void refresh();
  }, [refresh]);

  async function submitQuestion(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const validation = validateKnowledgeAsk({ question });
    if (!validation.valid) {
      setError(validation.error);
      return;
    }
    setAsking(true);
    setError(null);
    setNotice(null);
    try {
      const result = await request<KnowledgeAnswer>("/api/knowledge/ask", {
        method: "POST",
        body: JSON.stringify(validation.request),
      });
      setAnswer({
        answer: result.answer,
        citations: result.citations,
        model: result.model,
      });
      const history = await request<{ queries: KnowledgeQuery[] }>("/api/knowledge/queries?limit=10");
      setQueries(history.queries);
    } catch (caught) {
      setError(caught instanceof Error ? tError(t, caught.message) : t("kb.err.ask"));
    } finally {
      setAsking(false);
    }
  }

  async function submitSource(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const validation = validateKnowledgeSource({ url: sourceUrl });
    if (!validation.valid) {
      setError(validation.error);
      return;
    }
    setSavingSource(true);
    setError(null);
    setNotice(null);
    try {
      await request<{ source: KnowledgeSource }>("/api/knowledge/sources", {
        method: "POST",
        body: JSON.stringify(validation.request),
      });
      setSourceUrl("");
      setNotice(t("kb.notice.queued"));
      await refresh();
    } catch (caught) {
      setError(caught instanceof Error ? tError(t, caught.message) : t("kb.err.add"));
    } finally {
      setSavingSource(false);
    }
  }

  async function runSourceAction(source: KnowledgeSource, action: "recrawl" | "delete") {
    if (!isKnowledgeSourceId(source.id)) return;
    setBusySource(source.id);
    setError(null);
    setNotice(null);
    try {
      const method = action === "delete" ? "DELETE" : "POST";
      await request(
        `/api/knowledge/sources/${source.id}${action === "recrawl" ? "/recrawl" : ""}`,
        { method },
      );
      setNotice(action === "recrawl" ? t("kb.notice.recrawl") : t("kb.notice.deleted"));
      await refresh();
    } catch (caught) {
      setError(caught instanceof Error ? tError(t, caught.message) : t("kb.err.update"));
    } finally {
      setBusySource(null);
    }
  }

  const firecrawlConfigured = status?.firecrawl_configured ?? false;
  const vertexConfigured = status?.vertex_configured ?? false;

  return (
    <div className="space-y-6">
      <Card>
        <CardContent className="grid gap-4 pt-5 sm:grid-cols-2 xl:grid-cols-4">
          <div className="flex items-center justify-between gap-3">
            <span className="text-meta font-medium uppercase tracking-wider text-[var(--text-muted)]">Firecrawl</span>
            <Badge variant={firecrawlConfigured ? "positive" : "warning"}>
              {firecrawlConfigured ? t("kb.configured") : t("kb.notConfigured")}
            </Badge>
          </div>
          <div className="flex items-center justify-between gap-3">
            <span className="text-meta font-medium uppercase tracking-wider text-[var(--text-muted)]">Gemini (Vertex AI)</span>
            <Badge variant={vertexConfigured ? "positive" : "warning"}>
              {vertexConfigured ? t("kb.configured") : t("kb.notConfigured")}
            </Badge>
          </div>
          <div className="flex items-center justify-between gap-3">
            <span className="text-meta font-medium uppercase tracking-wider text-[var(--text-muted)]">{t("kb.readySources")}</span>
            <span className="font-mono text-sm">{status?.sources_ready ?? "—"}</span>
          </div>
          <div className="flex items-center justify-between gap-3">
            <span className="text-meta font-medium uppercase tracking-wider text-[var(--text-muted)]">{t("kb.chunks")}</span>
            <span className="font-mono text-sm">{status?.chunks ?? "—"}</span>
          </div>
        </CardContent>
      </Card>

      {error && <div role="alert" className="rounded border border-negative bg-negative-bg px-4 py-3 text-sm text-negative">{error}</div>}
      {notice && <div role="status" className="rounded border border-positive bg-positive-bg px-4 py-3 text-sm text-positive">{notice}</div>}

      <div className="grid gap-6 xl:grid-cols-12">
        <section className="space-y-6 xl:col-span-7">
          <Card>
            <CardHeader>
              <CardTitle>{t("kb.askTitle")}</CardTitle>
              <CardDescription>{t("kb.askDesc")}</CardDescription>
            </CardHeader>
            <CardContent>
              <form onSubmit={submitQuestion} className="space-y-3">
                <label htmlFor="knowledge-question" className="sr-only">{t("kb.question")}</label>
                <textarea
                  id="knowledge-question"
                  value={question}
                  onChange={(event) => setQuestion(event.target.value)}
                  maxLength={1000}
                  rows={4}
                  placeholder={t("kb.placeholder")}
                  className="w-full resize-y rounded border border-[var(--border)] bg-[var(--surface)] px-3 py-2 text-sm focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent"
                />
                <Button type="submit" disabled={asking || question.trim().length < 3}>
                  {asking ? t("kb.asking") : t("kb.ask")}
                </Button>
              </form>
              <p className="mt-3 text-xs text-[var(--text-muted)]">
                {t("kb.disclaimer")}
              </p>
              {answer && (
                <div className="mt-5 space-y-4 border-t border-[var(--border)] pt-4">
                  <div aria-live="polite" className="text-sm">
                    <AnswerWithCitations
                      answer={knowledgeAnswerText(answer.answer, answer.citations, t)}
                      citations={answer.citations}
                    />
                  </div>
                  {answer.citations.length > 0 && (
                    <div className="space-y-3">
                      {answer.citations.map((citation) => (
                        <article
                          key={`${citation.n}-${citation.source_id}`}
                          id={`knowledge-citation-${citation.n}`}
                          className="rounded border border-[var(--border)] bg-surface-subtle p-3"
                        >
                          <h3 className="font-medium">{citation.title || domain(citation.url)}</h3>
                          <a
                            href={citation.url}
                            target="_blank"
                            rel="noopener noreferrer"
                            className="text-xs text-[var(--accent)] underline underline-offset-2"
                          >
                            {domain(citation.url)}
                          </a>
                          <p className="mt-2 whitespace-pre-wrap text-sm text-[var(--text-muted)]">{citation.snippet}</p>
                        </article>
                      ))}
                    </div>
                  )}
                </div>
              )}
            </CardContent>
          </Card>

          <Card>
            <CardHeader>
              <CardTitle>{t("kb.history")}</CardTitle>
              <CardDescription>{t("kb.historyDesc")}</CardDescription>
            </CardHeader>
            <CardContent>
              {queries.length === 0 ? (
                <p className="text-sm text-[var(--text-muted)]">{loading ? t("common.loading") : t("kb.noQuestions")}</p>
              ) : (
                <ul className="space-y-3">
                  {queries.map((query) => (
                    <li key={query.id} className="border-b border-[var(--border)] pb-3 last:border-0">
                      <div className="flex flex-wrap items-center justify-between gap-2">
                        <p className="font-medium">{query.question}</p>
                        <time className="text-xs text-[var(--text-muted)]">{formatDateTime(query.created_at, locale)}</time>
                      </div>
                      <p className="mt-1 line-clamp-3 whitespace-pre-wrap text-sm text-[var(--text-muted)]">
                        {knowledgeAnswerText(query.answer, query.citations, t)}
                      </p>
                    </li>
                  ))}
                </ul>
              )}
            </CardContent>
          </Card>
        </section>

        <section className="space-y-6 xl:col-span-5">
          <Card>
            <CardHeader>
              <CardTitle>{t("kb.sources")}</CardTitle>
              <CardDescription>{t("kb.sourcesDesc")}</CardDescription>
            </CardHeader>
            <CardContent>
              <form onSubmit={submitSource} className="flex flex-col gap-2 sm:flex-row">
                <label htmlFor="knowledge-source-url" className="sr-only">{t("kb.sourceUrl")}</label>
                <input
                  id="knowledge-source-url"
                  type="url"
                  value={sourceUrl}
                  onChange={(event) => setSourceUrl(event.target.value)}
                  maxLength={2048}
                  placeholder="https://example.com/research"
                  disabled={!firecrawlConfigured || savingSource}
                  className="h-9 min-w-0 flex-1 rounded border border-[var(--border)] bg-[var(--surface)] px-3 text-sm disabled:opacity-60"
                />
                <Button type="submit" disabled={!firecrawlConfigured || savingSource}>
                  {savingSource ? t("kb.adding") : t("kb.addSource")}
                </Button>
              </form>
              {!firecrawlConfigured && (
                <p className="mt-2 text-xs text-[var(--text-muted)]">
                  {t("kb.configureFirecrawl")}
                </p>
              )}
              <div className="mt-4 overflow-x-auto">
                <table className="w-full min-w-[680px] text-left text-sm">
                  <thead className="border-b border-[var(--border)] text-xs uppercase text-[var(--text-muted)]">
                    <tr>
                      <th className="py-2 pr-3">{t("kb.col.url")}</th>
                      <th className="py-2 pr-3">{t("common.status")}</th>
                      <th className="py-2 pr-3">{t("kb.chunks")}</th>
                      <th className="py-2 pr-3">{t("kb.col.lastCrawled")}</th>
                      <th className="py-2">{t("kb.col.actions")}</th>
                    </tr>
                  </thead>
                  <tbody>
                    {sources.map((source) => (
                      <tr key={source.id} className="border-b border-[var(--border)] last:border-0">
                        <td className="max-w-[220px] py-3 pr-3">
                          <a href={source.url} target="_blank" rel="noopener noreferrer" className="block truncate text-[var(--accent)] hover:underline">
                            {source.title || domain(source.url)}
                          </a>
                          <span className="block truncate text-xs text-[var(--text-muted)]">{source.url}</span>
                          {source.error && <span className="mt-1 block text-xs text-negative">{source.error}</span>}
                        </td>
                        <td className="py-3 pr-3">
                          <Badge variant={
                            source.status === "ready" ? "positive" :
                              source.status === "failed" ? "negative" : "warning"
                          }>{tStatus(t, source.status)}</Badge>
                        </td>
                        <td className="py-3 pr-3 font-mono">{source.chunks_count}</td>
                        <td className="py-3 pr-3 text-xs text-[var(--text-muted)]">{formatDateTime(source.last_crawled_at, locale)}</td>
                        <td className="py-3">
                          <div className="flex gap-1">
                            <Button
                              type="button"
                              variant="outline"
                              size="sm"
                              disabled={busySource === source.id}
                              onClick={() => void runSourceAction(source, "recrawl")}
                            >
                              {t("kb.recrawl")}
                            </Button>
                            <Button
                              type="button"
                              variant="destructive"
                              size="sm"
                              disabled={busySource === source.id}
                              onClick={() => void runSourceAction(source, "delete")}
                            >
                              {t("common.delete")}
                            </Button>
                          </div>
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
                {sources.length === 0 && (
                  <p className="py-5 text-center text-sm text-[var(--text-muted)]">
                    {loading ? t("kb.loadingSources") : t("kb.noSources")}
                  </p>
                )}
              </div>
            </CardContent>
          </Card>
        </section>
      </div>
    </div>
  );
}
