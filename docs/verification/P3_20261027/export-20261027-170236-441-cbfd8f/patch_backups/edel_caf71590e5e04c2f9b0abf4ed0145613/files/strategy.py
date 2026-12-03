"""Deliberately faulty same-period signal for the recovery exercise."""


def positions(prices):
    result = []
    for index in range(len(prices)):
        position = 0
        if index >= 1 and prices[index] > prices[index - 1]:
            position = 1
        result = result + [position]
    return result
