import { clsx, type ClassValue } from "clsx";
import { twMerge } from "tailwind-merge";

// Fusionne des classes Tailwind sans doublon (utilitaire standard de shadcn).
export function cn(...inputs: ClassValue[]) {
  return twMerge(clsx(inputs));
}
