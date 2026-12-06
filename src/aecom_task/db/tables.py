from sqlalchemy import (
    Boolean,
    CheckConstraint,
    ForeignKey,
    ForeignKeyConstraint,
    Integer,
    Text,
    UniqueConstraint,
    false,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


class Base(DeclarativeBase):
    pass


class Building(Base):
    __tablename__ = "buildings"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(Text)
    archived: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())


class Floor(Base):
    __tablename__ = "floors"
    __table_args__ = (UniqueConstraint("building_id", "level"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    building_id: Mapped[int] = mapped_column(
        ForeignKey("buildings.id", ondelete="CASCADE"), index=True
    )
    floor_name: Mapped[str] = mapped_column(Text)
    level: Mapped[int] = mapped_column(Integer)


class Room(Base):
    __tablename__ = "rooms"
    __table_args__ = (
        UniqueConstraint("floor_id", "source_id"),  # prevent duplicate room ids in the same floor
        UniqueConstraint("id", "floor_id"),  # target for composite FKs
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    floor_id: Mapped[int] = mapped_column(ForeignKey("floors.id", ondelete="CASCADE"), index=True)
    source_id: Mapped[int] = mapped_column(Integer)  # id from input file
    name: Mapped[str] = mapped_column(Text)
    category: Mapped[str] = mapped_column(Text)


class RoomAdjacency(Base):
    __tablename__ = "room_adjacency"
    __table_args__ = (
        CheckConstraint("room_a_id < room_b_id"),
    )  # Room adjancency displayed in one order only (e.g [2,1] and [1,2])

    room_a_id: Mapped[int] = mapped_column(
        ForeignKey("rooms.id", ondelete="CASCADE"), primary_key=True
    )
    room_b_id: Mapped[int] = mapped_column(
        ForeignKey("rooms.id", ondelete="CASCADE"), primary_key=True
    )


class Door(Base):
    __tablename__ = "doors"
    __table_args__ = (
        UniqueConstraint("floor_id", "source_id"),
        UniqueConstraint("id", "floor_id"),  # target for composite FK
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    floor_id: Mapped[int] = mapped_column(ForeignKey("floors.id", ondelete="CASCADE"), index=True)
    source_id: Mapped[int] = mapped_column(Integer)  # id from input file
    is_external: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())


class DoorRoom(Base):
    __tablename__ = "door_rooms"
    __table_args__ = (
        ForeignKeyConstraint(
            ["door_id", "floor_id"], ["doors.id", "doors.floor_id"], ondelete="CASCADE"
        ),
        ForeignKeyConstraint(
            ["room_id", "floor_id"], ["rooms.id", "rooms.floor_id"], ondelete="CASCADE"
        ),
    )

    door_id: Mapped[int] = mapped_column(Integer, primary_key=True)
    room_id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    floor_id: Mapped[int] = mapped_column(Integer)
