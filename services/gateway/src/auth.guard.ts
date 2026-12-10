import { CanActivate, ExecutionContext, Injectable, UnauthorizedException } from '@nestjs/common';
import { Request } from 'express';

@Injectable()
export class ApiKeyGuard implements CanActivate {
  canActivate(context: ExecutionContext): boolean {
    const req = context.switchToHttp().getRequest<Request>();
    if (req.path === '/health') {
      return true;
    }

    const expected = process.env.GATEWAY_API_KEY || 'dispatch-dev-key';
    const headerKey = req.header('x-api-key');
    const authHeader = req.header('authorization');
    const bearerKey = authHeader?.startsWith('Bearer ')
      ? authHeader.slice('Bearer '.length).trim()
      : undefined;
    // Browser EventSource cannot set custom headers, so SSE also accepts ?apiKey=
    const queryKey = typeof req.query?.apiKey === 'string' ? req.query.apiKey : undefined;

    const supplied = headerKey || bearerKey || queryKey;
    if (!supplied || supplied !== expected) {
      throw new UnauthorizedException('Invalid or missing gateway API key');
    }
    return true;
  }
}
