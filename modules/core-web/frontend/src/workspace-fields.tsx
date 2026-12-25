import { useId, type ComponentProps } from "react";
import { InputField, SelectField, TextAreaField } from "@da/ui";
export function Input(props: Omit<ComponentProps<typeof InputField>, "id">) {
  return <InputField {...props} id={useId()} />;
}
export function Select(props: Omit<ComponentProps<typeof SelectField>, "id">) {
  return <SelectField {...props} id={useId()} />;
}
export function Text(props: Omit<ComponentProps<typeof TextAreaField>, "id">) {
  return <TextAreaField {...props} id={useId()} />;
}
export type Navigate = (page: string) => void;
