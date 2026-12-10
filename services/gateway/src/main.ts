import 'reflect-metadata';
import { randomUUID } from 'node:crypto';
import { NestFactory } from '@nestjs/core';
import { NextFunction, Request, Response } from 'express';
import { AppModule } from './app.module';

async function bootstrap() {
  const app = await NestFactory.create(AppModule);
  app.enableCors({ origin: true });

  app.use((req: Request & { requestId?: string }, res: Response, next: NextFunction) => {
    const rid = (req.header('x-request-id') || randomUUID()).toString();
    req.requestId = rid;
    res.setHeader('x-request-id', rid);
    const start = Date.now();
    res.on('finish', () => {
      console.log(`[gateway] ${req.method} ${req.path} ${res.statusCode} ${Date.now() - start}ms rid=${rid}`);
    });
    next();
  });

  const port = Number(process.env.PORT || 4000);
  await app.listen(port, '0.0.0.0');
  console.log(`Dispatch gateway listening on port ${port}`);
}

bootstrap();
