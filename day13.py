# import sys
# lst = [1,2,23,55]
# print(sys.getsizeof(lst))



# import sys
# tup = (1,2,23,55)
# print(sys.getsizeof(tup))




from geopy.geocoders import nominatim
geolocator=nominatim(user_agent="geoapi")
location=geolocator.reverse("12.97,77.59")
print(location.address)
