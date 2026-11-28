import type { SubmitFunction } from "$app/forms";
import type { PageServerData } from "../../../routes/$types.js";

export type ReaderPageData = PageServerData;
export type PageBook = ReaderPageData["books"][number];
export type MediaType = "ebook" | "audiobook";

export type FormState =
  | {
      message?: string;
      error?: boolean;
      token?: string;
      id?: number;
      undo_id?: number;
      undo_decisions?: Array<{ id: number; decision_id: number }>;
      undo_label?: string;
      editSource?: {
        id: number;
        label: string;
        url: string;
      };
      sourcePreview?: {
        id: number;
        url: string;
        count: number;
        rawCount: number;
        includeGenres: string;
        excludeGenres: string;
      };
      zeroMatchConfirm?: {
        id: number;
        url: string;
        rawCount: number;
        includeGenres: string;
        excludeGenres: string;
      };
    }
  | null
  | undefined;

export type ReadingHistoryItem = {
  id: number;
  title: string;
  author: string;
  rating: number | null;
  read_at: string | null;
  source: string;
  created_at: string;
  rank_score: number | null;
  algorithm_score: number | null;
  algorithm_explanation: string[];
  metadata_confidence: number | null;
};

export type OptimisticChange = {
  commit?: () => void;
  rollback?: () => void;
};

export type OptimisticFactory = (formData: FormData) => OptimisticChange | void;

export type SetPendingFn = (
  key: string,
  optimistic?: OptimisticFactory,
) => SubmitFunction;
