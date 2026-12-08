import { useQuery, type UseQueryOptions } from "@tanstack/react-query";
import { get, type Page } from "./api";

export type Row = Record<string, unknown>;
type Query = Record<string, string | number | boolean | null | undefined>;

/** Lists come back either as a plain array or as a Page; callers just want rows. */
export function rowsOf<T = Row>(data: T[] | Page<T> | undefined): T[] | undefined {
  if (!data) return undefined;
  return Array.isArray(data) ? data : data.items;
}

export function useList<T = Row>(key: string, path: string, query?: Query,
  opts?: Partial<UseQueryOptions<T[] | Page<T>>>) {
  const q = useQuery<T[] | Page<T>>({ queryKey: [key, path, query], queryFn: () => get<T[] | Page<T>>(path, query), ...opts });
  return { ...q, rows: rowsOf<T>(q.data) };
}

export function useGet<T>(key: string, path: string, query?: Query, opts?: Partial<UseQueryOptions<T>>) {
  return useQuery<T>({ queryKey: [key, path, query], queryFn: () => get<T>(path, query), ...opts });
}
