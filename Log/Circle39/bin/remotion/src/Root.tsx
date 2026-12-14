import React from "react";
import { Composition } from "remotion";
import { TitleCard, type TitleCardProps } from "./TitleCard";

const titleCardDefaults: TitleCardProps = {
  title: "写·字",
  subtitle: "一个根关键帧，一条首尾帧通道",
  tag: "CardStudio · Circle39 · Remotion 实测",
};

export const RemotionRoot: React.FC = () => {
  return (
    <>
      <Composition
        id="TitleCard"
        component={TitleCard}
        durationInFrames={150}
        fps={30}
        width={1280}
        height={720}
        defaultProps={titleCardDefaults}
      />
    </>
  );
};
