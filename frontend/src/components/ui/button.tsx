import { Button as ButtonPrimitive } from "@base-ui/react/button"
import { cva, type VariantProps } from "class-variance-authority"
import { cn } from "@/lib/utils"

// Bouton conforme à DESIGN.md : hauteur min 44 px, rayon md, jamais de pilule ni de dégradé.
// Survol : la variante `hover:` de Tailwind 4 n'agit que sous `@media (hover: hover)`.
// Focus clavier : anneau 2 px `focus-ring` décalé de 2 px. Désactivé : opacité 0,5 + aria-disabled.
const buttonVariants = cva(
  "group/button inline-flex shrink-0 items-center justify-center gap-2 rounded-md border border-transparent label whitespace-nowrap transition-colors select-none outline-none focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-focus-ring active:translate-y-px disabled:pointer-events-none disabled:opacity-50 aria-disabled:pointer-events-none aria-disabled:opacity-50 [&_svg]:pointer-events-none [&_svg]:shrink-0 [&_svg]:[stroke-width:1.75] [&_svg:not([class*='size-'])]:size-4",
  {
    variants: {
      variant: {
        primary: "bg-accent text-on-accent hover:bg-accent-hover active:bg-accent-hover",
        secondary:
          "border-border-strong bg-surface-raised text-ink hover:bg-surface active:bg-surface",
        danger: "bg-danger text-on-danger hover:bg-danger/90 active:bg-danger/80",
        ghost: "text-ink hover:bg-surface active:bg-surface",
      },
      size: {
        default: "min-h-touch px-4",
        large: "min-h-12 px-4",
        icon: "size-touch",
      },
    },
    defaultVariants: {
      variant: "primary",
      size: "default",
    },
  }
)

function Button({
  className,
  variant = "primary",
  size = "default",
  disabled,
  ...props
}: ButtonPrimitive.Props & VariantProps<typeof buttonVariants>) {
  return (
    <ButtonPrimitive
      data-slot="button"
      className={cn(buttonVariants({ variant, size, className }))}
      {...props}
      disabled={disabled}
      aria-disabled={disabled ? true : undefined}
    />
  )
}

export { Button, buttonVariants }
