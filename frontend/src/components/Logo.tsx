/** The Qirat mark (a ring with a diamond forming the letter Q). Decorative: the name is always written next to it. */
export default function Logo({ className = "" }: { className?: string }) {
  return <img src="/logo.png" alt="" aria-hidden="true" className={`logo ${className}`.trim()} width={512} height={512} draggable={false} />;
}
