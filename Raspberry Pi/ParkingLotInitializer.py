#in-memory parking lot model used for testing before the db was wired up
class ParkingLotInitializer:
    def __init__(self, floors, spaces_per_floor=None):
        self.total_cars = 0
        self.floors = floors

        #prompt for floor sizes if not provided
        if spaces_per_floor is None:
            self.spaces_per_floor = {i: int(input(f"Enter the number of spaces for floor {i}: ")) for i in range(1, floors + 1)}
        else:
            self.spaces_per_floor = {i: spaces_per_floor[i-1] for i in range(1, floors + 1)}

        self.floor_counts = {i: 0 for i in range(1, floors + 1)}

    def car_enters(self, floor):
        if floor in self.floor_counts and self.floor_counts[floor] < self.spaces_per_floor[floor]:
            self.total_cars += 1
            self.floor_counts[floor] += 1
            print(f"Car entered on floor {floor}. Total cars: {self.total_cars}. Cars on floor {floor}: {self.floor_counts[floor]}")
        else:
            print(f"Floor {floor} is full or invalid.")

    def car_exits(self, floor):
        if floor in self.floor_counts and self.floor_counts[floor] > 0:
            self.total_cars -= 1
            self.floor_counts[floor] -= 1
            print(f"Car exited from floor {floor}. Total cars: {self.total_cars}. Cars on floor {floor}: {self.floor_counts[floor]}")
        else:
            print(f"No cars on floor {floor} to exit.")

    def move_car_up(self, current_floor):
        #check the car exists and the floor above has space
        if current_floor < self.floors and self.floor_counts[current_floor] > 0 and self.floor_counts[current_floor + 1] < self.spaces_per_floor[current_floor + 1]:
            self.floor_counts[current_floor] -= 1
            self.floor_counts[current_floor + 1] += 1
            print(f"Car moved up from floor {current_floor} to floor {current_floor + 1}")
            self.display_floor_counts()
        else:
            print(f"Cannot move car up from floor {current_floor}")

    def move_car_down(self, current_floor):
        #check the car exists and the floor below has space
        if current_floor > 1 and self.floor_counts[current_floor] > 0 and self.floor_counts[current_floor - 1] < self.spaces_per_floor[current_floor - 1]:
            self.floor_counts[current_floor] -= 1
            self.floor_counts[current_floor - 1] += 1
            print(f"Car moved down from floor {current_floor} to floor {current_floor - 1}")
            self.display_floor_counts()
        else:
            print(f"Cannot move car down from floor {current_floor}")

    def display_floor_counts(self):
        print("Current car counts by floor:")
        for floor, count in self.floor_counts.items():
            percentage = (count / self.spaces_per_floor[floor]) * 100
            print(f"Floor {floor}: {count}/{self.spaces_per_floor[floor]} cars ({percentage:.2f}%)")


if __name__ == "__main__":
    spaces = [10, 15, 20]
    parking_lot = ParkingLotInitializer(floors=3, spaces_per_floor=spaces)
    parking_lot.car_enters(1)
    parking_lot.move_car_up(1)
    parking_lot.move_car_down(2)
    parking_lot.car_exits(1)
    parking_lot.display_floor_counts()
