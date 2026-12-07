import { useStore } from "zustand";
import { createEditorStore, type EditorState } from "./editor";

export const editorStore = createEditorStore();

export function useEditor<T>(selector: (s: EditorState) => T): T {
  return useStore(editorStore, selector);
}
