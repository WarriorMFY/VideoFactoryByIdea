import React from "react";
import {
  AbsoluteFill,
  interpolate,
  spring,
  useCurrentFrame,
  useVideoConfig,
} from "remotion";

export type TitleCardProps = {
  title: string;
  subtitle: string;
  tag: string;
};

const INK = "#0d1117";
const PAPER = "#f3efe6";
const ACCENT = "#c8a15a";

const CN_FONT =
  '"Microsoft YaHei", "Microsoft JhengHei", "PingFang SC", "Noto Sans SC", sans-serif';

const SPRING = { damping: 200, mass: 0.9, stiffness: 110 };

export const TitleCard: React.FC<TitleCardProps> = ({ title, subtitle, tag }) => {
  const frame = useCurrentFrame();
  const { fps, durationInFrames } = useVideoConfig();

  const titleIn = spring({ frame, fps, config: SPRING, durationInFrames: 38 });
  const lineIn = spring({
    frame: frame - 14,
    fps,
    config: SPRING,
    durationInFrames: 46,
  });
  const subtitleIn = spring({
    frame: frame - 28,
    fps,
    config: SPRING,
    durationInFrames: 38,
  });
  const exit = interpolate(
    frame,
    [durationInFrames - 20, durationInFrames - 2],
    [1, 0],
    { extrapolateLeft: "clamp", extrapolateRight: "clamp" },
  );
  const breathe = Math.sin(frame / 18) * 0.012;

  return (
    <AbsoluteFill
      style={{
        backgroundColor: INK,
        backgroundImage: `radial-gradient(circle at 50% 42%, #1b2430 0%, ${INK} 62%)`,
        opacity: exit,
        fontFamily: CN_FONT,
        color: PAPER,
      }}
    >
      {/* 纸边细线：交代画幅，不参与叙事 */}
      <AbsoluteFill
        style={{
          margin: 48,
          border: "1px solid rgba(243,239,230,0.12)",
        }}
      />

      <AbsoluteFill
        style={{
          justifyContent: "center",
          alignItems: "center",
        }}
      >
        <div
          style={{
            translate: `0px ${interpolate(titleIn, [0, 1], [26, 0])}px`,
            scale: `${0.96 + titleIn * 0.04 + breathe}`,
            opacity: titleIn,
            fontSize: 132,
            fontWeight: 700,
            letterSpacing: "0.08em",
            textShadow: "0 12px 40px rgba(0,0,0,0.55)",
            lineHeight: 1,
          }}
        >
          {title}
        </div>

        <div
          style={{
            marginTop: 40,
            height: 2,
            width: 520 * lineIn,
            background: `linear-gradient(90deg, transparent, ${ACCENT}, transparent)`,
          }}
        />

        <div
          style={{
            marginTop: 34,
            translate: `0px ${interpolate(subtitleIn, [0, 1], [16, 0])}px`,
            opacity: subtitleIn,
            fontSize: 34,
            letterSpacing: "0.16em",
            color: "rgba(243,239,230,0.78)",
            fontWeight: 300,
          }}
        >
          {subtitle}
        </div>
      </AbsoluteFill>

      {/* 底部：标签 + 时间码（Remotion 里帧即时间） */}
      <div
        style={{
          position: "absolute",
          left: 56,
          bottom: 40,
          fontSize: 18,
          letterSpacing: "0.14em",
          color: "rgba(200,161,90,0.85)",
          opacity: subtitleIn,
          fontWeight: 300,
        }}
      >
        {tag}
      </div>
      <div
        style={{
          position: "absolute",
          right: 56,
          bottom: 40,
          fontSize: 18,
          letterSpacing: "0.12em",
          fontVariantNumeric: "tabular-nums",
          color: "rgba(243,239,230,0.45)",
          fontWeight: 300,
        }}
      >
        {(frame / fps).toFixed(2)}s / {(durationInFrames / fps).toFixed(2)}s
      </div>

      {/* 进度条：纯代码计算，不需要任何后期 */}
      <div
        style={{
          position: "absolute",
          left: 0,
          bottom: 0,
          height: 3,
          width: `${(frame / durationInFrames) * 100}%`,
          backgroundColor: ACCENT,
          opacity: 0.7,
        }}
      />
    </AbsoluteFill>
  );
};
