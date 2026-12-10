import { BadRequestException, PipeTransform } from '@nestjs/common';
import { z, ZodSchema } from 'zod';

export const CreateTicketSchema = z.object({
  ticket_id: z.string().min(1).optional(),
  customer_id: z.string().min(1),
  subject: z.string().min(3).max(200),
  body: z.string().min(3).max(5000),
  order_id: z.string().min(1).nullable().optional(),
  channel: z.enum(['web', 'email', 'api']).default('web'),
});

export const ApprovalDecisionSchema = z.object({
  approved: z.boolean(),
  reviewer: z.string().min(1).default('human:supervisor1'),
  comment: z.string().max(500).default(''),
});

export type CreateTicketDto = z.infer<typeof CreateTicketSchema>;
export type ApprovalDecisionDto = z.infer<typeof ApprovalDecisionSchema>;

export class ZodValidationPipe implements PipeTransform {
  constructor(private readonly schema: ZodSchema) {}

  transform(value: unknown) {
    const parsed = this.schema.safeParse(value);
    if (!parsed.success) {
      throw new BadRequestException({
        message: 'Validation failed',
        issues: parsed.error.flatten().fieldErrors,
      });
    }
    return parsed.data;
  }
}
