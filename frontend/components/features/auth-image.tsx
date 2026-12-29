'use client';

import { forwardRef, useEffect, useRef, useState, type ImgHTMLAttributes } from 'react';
import { imagesApi } from '@/lib/api';

interface AuthImageProps extends Omit<ImgHTMLAttributes<HTMLImageElement>, 'src' | 'onError'> {
  src: string;
  onError?: () => void;
}

/**
 * <img> for files that belong to a user.
 *
 * A plain <img src> cannot send the Authorization header, so the file is
 * fetched through the API client and shown from memory. While a new `src` is
 * loading, the previous picture stays visible.
 */
export const AuthImage = forwardRef<HTMLImageElement, AuthImageProps>(
  ({ src, onError, alt = '', ...props }, ref) => {
    const [objectUrl, setObjectUrl] = useState<string>();
    const onErrorRef = useRef(onError);
    onErrorRef.current = onError;

    useEffect(() => {
      const controller = new AbortController();
      let url: string | undefined;

      imagesApi
        .getBlob(src, controller.signal)
        .then((blob) => {
          if (controller.signal.aborted) return;
          url = URL.createObjectURL(blob);
          setObjectUrl(url);
        })
        .catch(() => {
          if (!controller.signal.aborted) onErrorRef.current?.();
        });

      return () => {
        controller.abort();
        if (url) URL.revokeObjectURL(url);
      };
    }, [src]);

    return (
      // eslint-disable-next-line @next/next/no-img-element
      <img ref={ref} {...props} src={objectUrl} alt={alt} onError={() => onErrorRef.current?.()} />
    );
  }
);
AuthImage.displayName = 'AuthImage';
