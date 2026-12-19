"use client"

import * as React from "react"
import { FieldError } from "react-hook-form"
import { Eye, EyeOff } from "lucide-react"
import { useIntl } from "react-intl"

import { cn } from "@/lib/utils"
import { Input } from "@/components/ui/input"
import { Label } from "@/components/ui/label"
import { validationMessage } from "@/lib/validations/authMessages"

interface FormInputProps extends React.ComponentProps<typeof Input> {
  label: string
  error?: FieldError
}

const FormInput = React.forwardRef<HTMLInputElement, FormInputProps>(
  ({ className, label, error, id, type, ...props }, ref) => {
    const intl = useIntl()
    const generatedId = React.useId()
    const inputId = id || generatedId
    const isPassword = type === "password"
    const [showPassword, setShowPassword] = React.useState(false)

    return (
      <div className="flex flex-col gap-2">
        <Label
          htmlFor={inputId}
          className="text-[11px] font-medium text-faint"
        >
          {label}
        </Label>
        <div className="relative">
          <Input
            ref={ref}
            id={inputId}
            type={isPassword && showPassword ? "text" : type}
            className={cn(
              "h-11 border-line2 bg-background shadow-none focus-visible:border-spot-text",
              error && "border-destructive focus-visible:ring-destructive/50",
              isPassword && "pr-10",
              className
            )}
            aria-invalid={!!error}
            aria-describedby={error ? `${inputId}-error` : undefined}
            {...props}
          />
          {isPassword && (
            <button
              type="button"
              onClick={() => setShowPassword((prev) => !prev)}
              className="absolute right-0 top-1/2 -translate-y-1/2 inline-flex size-10 items-center justify-center text-faint hover:text-spot-text transition-colors"
              tabIndex={-1}
              aria-label={
                showPassword
                  ? intl.formatMessage({ id: "auth.field.hide_password", defaultMessage: "Hide password" })
                  : intl.formatMessage({ id: "auth.field.show_password", defaultMessage: "Show password" })
              }
            >
              {showPassword ? (
                <EyeOff className="size-4" />
              ) : (
                <Eye className="size-4" />
              )}
            </button>
          )}
        </div>
        {error && (
          <p
            id={`${inputId}-error`}
            className="text-[13px] text-block-text"
          >
            {validationMessage(intl, error.message)}
          </p>
        )}
      </div>
    )
  }
)

FormInput.displayName = "FormInput"

export { FormInput }
