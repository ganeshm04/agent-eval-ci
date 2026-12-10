import {
  Body,
  Controller,
  Get,
  HttpException,
  MessageEvent,
  Param,
  Post,
  Req,
  Sse,
} from '@nestjs/common';
import { Request } from 'express';
import { Observable, from, interval, of } from 'rxjs';
import { catchError, map, startWith, switchMap } from 'rxjs/operators';
import {
  ApprovalDecisionDto,
  ApprovalDecisionSchema,
  CreateTicketDto,
  CreateTicketSchema,
  ZodValidationPipe,
} from './schemas';

const ORCHESTRATOR_URL = process.env.ORCHESTRATOR_URL || 'http://127.0.0.1:8000';

@Controller()
export class TicketsController {
  private async proxy(path: string, init: RequestInit, req: Request): Promise<unknown> {
    const requestId = (req as Request & { requestId?: string }).requestId || '';
    const res = await fetch(`${ORCHESTRATOR_URL}${path}`, {
      ...init,
      headers: {
        'content-type': 'application/json',
        'x-request-id': requestId,
        ...(init.headers || {}),
      },
    });
    const text = await res.text();
    let payload: unknown = text;
    try {
      payload = text ? JSON.parse(text) : {};
    } catch {
      payload = { detail: text };
    }
    if (!res.ok) {
      throw new HttpException(payload as Record<string, unknown>, res.status);
    }
    return payload;
  }

  @Get('health')
  health() {
    return { status: 'ok' };
  }

  @Get('tickets')
  listTickets(@Req() req: Request) {
    return this.proxy('/tickets', { method: 'GET' }, req);
  }

  @Post('tickets')
  createTicket(
    @Body(new ZodValidationPipe(CreateTicketSchema)) body: CreateTicketDto,
    @Req() req: Request,
  ) {
    return this.proxy(
      '/tickets',
      { method: 'POST', body: JSON.stringify(body) },
      req,
    );
  }

  @Get('tickets/:id')
  getTicket(@Param('id') id: string, @Req() req: Request) {
    return this.proxy(`/tickets/${encodeURIComponent(id)}`, { method: 'GET' }, req);
  }

  @Post('tickets/:id/approve')
  approveTicket(
    @Param('id') id: string,
    @Body(new ZodValidationPipe(ApprovalDecisionSchema)) body: ApprovalDecisionDto,
    @Req() req: Request,
  ) {
    return this.proxy(
      `/tickets/${encodeURIComponent(id)}/approve`,
      { method: 'POST', body: JSON.stringify(body) },
      req,
    );
  }

  @Sse('tickets/:id/stream')
  streamTicket(@Param('id') id: string, @Req() req: Request): Observable<MessageEvent> {
    return interval(2000).pipe(
      startWith(0),
      switchMap(() =>
        from(this.proxy(`/tickets/${encodeURIComponent(id)}`, { method: 'GET' }, req)).pipe(
          map((data) => ({ data }) as MessageEvent),
          catchError((err) => of({ data: { error: String(err?.message || err) } } as MessageEvent)),
        ),
      ),
    );
  }
}
