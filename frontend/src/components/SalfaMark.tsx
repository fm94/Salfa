/* The Salfa mark: gradient tile with a white S. */

export function SalfaMark({ size = 28 }: { size?: number }) {
  return (
    <span className="brand__mark" style={{ width: size, height: size, borderRadius: Math.round(size * 0.29) }} aria-hidden="true">
      <svg viewBox="0 0 32 32" fill="none" style={{ width: Math.round(size * 0.64), height: Math.round(size * 0.64) }}>
        <path
          d="M22.6 10.4c-1.3-1.7-3.4-2.5-5.8-2.5-3.7 0-6.6 2.1-6.6 5.2 0 2.8 1.9 4.3 5.1 5.1l2.2.5c1.6.4 2.5 1 2.5 2.1 0 1.2-1.2 2-3 2-1.9 0-3.4-.8-4.4-2.3l-2.5 2.1c1.4 2.2 3.8 3.4 6.8 3.4 4 0 6.8-2.1 6.8-5.4 0-2.8-1.8-4.3-5.2-5.2l-2.2-.5c-1.5-.4-2.4-.9-2.4-2 0-1.1 1.1-1.8 2.6-1.8 1.5 0 2.7.6 3.6 1.7l2.3-1.4z"
          fill="#fff"
        />
      </svg>
    </span>
  );
}
